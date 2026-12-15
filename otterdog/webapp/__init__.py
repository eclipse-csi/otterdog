#  *******************************************************************************
#  Copyright (c) 2023-2025 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import os
from datetime import datetime
from importlib import import_module
from importlib.util import find_spec
from typing import TYPE_CHECKING, Any

from quart import Quart
from quart.json.provider import DefaultJSONProvider
from quart_auth import QuartAuth
from quart_redis import RedisHandler  # type: ignore
from redis import exceptions as redis_exceptions
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff

from otterdog.cache import set_github_cache

from .db import Mongo, init_mongo_database
from .filters import register_filters
from .utils import close_rest_apis, get_github_ghproxy_cache, get_temporary_base_directory

if TYPE_CHECKING:
    from .config import AppConfig

_BLUEPRINT_MODULES: list[str] = ["home", "api", "internal", "auth"]

# Redis answers within milliseconds: without timeouts, a command sent to a node that went down waits until
# TCP gives up, which takes minutes, e.g. while holding the lock that serializes the creation of tokens.
# The event loop measures them, and the evaluation of a large configuration blocks it for seconds: a connection
# is given as long as a command, a shorter timeout would fail it although Redis answers
_REDIS_CONNECT_TIMEOUT_IN_SECONDS = 5.0
_REDIS_COMMAND_TIMEOUT_IN_SECONDS = 5.0

# waits 0.5s, 1s then 2s before retrying a command: covers a dropped connection, not an outage of Redis
_REDIS_RETRIES = 3
_REDIS_RETRY_BACKOFF_BASE_IN_SECONDS = 0.25
_REDIS_RETRY_BACKOFF_CAP_IN_SECONDS = 2.0

mongo = Mongo()
redis_handler = RedisHandler()
auth_manager: QuartAuth | None = None


class OtterdogQuart(Quart):
    def ensure_async(self, func):  # type: ignore[override]
        # tasks are scheduled as callable objects having an async __call__, which inspect.iscoroutinefunction
        # does not detect: Quart would run them in an executor and never await the returned coroutine
        if not inspect.isroutine(func) and inspect.iscoroutinefunction(type(func).__call__):
            return func

        return super().ensure_async(func)


def redis_connection_options() -> dict[str, Any]:
    """
    Options of the connection to Redis, shared by all its uses in the webapp.

    A command whose connection drops while it runs is retried on a new connection, and gives up after
    about 25s at worst, on a node that does not answer anymore: a new connection waits to be established, or for
    the answer to its handshake, as long as a command does.

    Getting a connection from the pool is not retried: the pool connects while holding its lock, the commands
    would queue behind each other's retries while Redis cannot be reached, instead of failing after a single
    attempt.
    """
    return {
        "socket_connect_timeout": _REDIS_CONNECT_TIMEOUT_IN_SECONDS,
        "socket_timeout": _REDIS_COMMAND_TIMEOUT_IN_SECONDS,
        "retry": Retry(
            ExponentialBackoff(cap=_REDIS_RETRY_BACKOFF_CAP_IN_SECONDS, base=_REDIS_RETRY_BACKOFF_BASE_IN_SECONDS),
            _REDIS_RETRIES,
        ),
        # without them, the client raises the first error of a command whatever the retry, adding OSError
        # would retry connecting to a host that cannot be reached, within the lock of the pool
        "retry_on_error": [redis_exceptions.ConnectionError, redis_exceptions.TimeoutError],
    }


def register_extensions(app):
    mongo.init_app(app)
    redis_handler.init_app(app, **redis_connection_options())

    if app.config["GITHUB_CLIENT_ID"] is not None:
        from otterdog.webapp.auth import User

        global auth_manager

        auth_manager = QuartAuth(cookie_secure=False)  # type: ignore

        auth_manager.user_class = User
        auth_manager.init_app(app)
    else:

        @app.context_processor
        async def dummy_user() -> dict[str, Any]:
            return {
                "current_user": None,
            }


def register_github_webhook(app) -> None:
    webhook_fqn = "otterdog.webapp.webhook"
    spec = find_spec(webhook_fqn)
    if spec is not None:
        module = import_module(webhook_fqn)
        module.webhook.init_app(app)


def register_blueprints(app):
    for module_name in _BLUEPRINT_MODULES:
        if module_name == "auth" and auth_manager is None:
            continue

        routes_fqn = f"otterdog.webapp.{module_name}.routes"
        spec = find_spec(routes_fqn)
        if spec is not None:
            module = import_module(routes_fqn)
            app.register_blueprint(module.blueprint)


def configure_database(app):
    @app.before_serving
    async def configure():
        async with app.app_context():
            await init_mongo_database(mongo)


def create_app(app_config: AppConfig):
    app = OtterdogQuart(
        app_config.QUART_APP,
        static_url_path="/assets",
        static_folder="static/assets",
    )
    app.config.from_object(app_config)

    manifest = {}
    manifest_path = os.path.join(app.root_path, "static/assets/manifest.json")
    try:
        with open(manifest_path) as content:
            manifest = json.load(content)
    except OSError as exception:
        # the assets are only needed to actually serve pages, requiring them to be built would
        # make the app impossible to instantiate in a test
        if not getattr(app_config, "TESTING", False):
            raise RuntimeError(f"Manifest file not found at '{manifest_path}'. Run `npm run build`.") from exception

        app.logger.warning("no manifest file found at '%s', assets are served unhashed", manifest_path)

    @functools.cache
    def content_hash(file_path: str) -> str | None:
        try:
            with open(os.path.join(app.static_folder, file_path), "rb") as content:  # type: ignore[arg-type]
                return hashlib.sha256(content.read()).hexdigest()[:8]
        except OSError:
            return None

    @app.context_processor
    def context_processor():
        def asset(file_path):
            if file_path in manifest:
                return f"/assets/{manifest[file_path]['file']}"

            # files copied as is (vendor and third party ones) keep their name across versions,
            # the hash of their content makes browsers fetch them again once they change
            file_hash = content_hash(file_path)
            if file_hash is not None:
                return f"/assets/{file_path}?v={file_hash}"

            app.logger.error(f"did not find asset {file_path}")
            return f"/assets/{file_path}"

        # the documentation, linked by the menu
        return {"asset": asset, "documentation_url": app.config["DOCUMENTATION_URL"]}

    set_github_cache(get_github_ghproxy_cache(app.config))

    register_extensions(app)
    register_github_webhook(app)
    register_blueprints(app)
    configure_database(app)

    register_filters(app)

    class CustomJSONProvider(DefaultJSONProvider):
        def default(self, o):
            if isinstance(o, datetime):
                return o.isoformat()
            return super().default(o)

    app.json = CustomJSONProvider(app)

    @app.after_serving
    async def close_resources() -> None:
        from aioshutil import rmtree

        app.logger.info("shutting down app")

        await rmtree(get_temporary_base_directory(app))
        await close_rest_apis()

    return app
