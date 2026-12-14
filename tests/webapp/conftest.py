#  *******************************************************************************
#  Copyright (c) 2024 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import asyncio
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest

# Dummy values for settings that decouple/otterdog.webapp.config requires but have no
# built-in default, so the test suite never depends on a developer's local .env file.
os.environ.setdefault("BASE_URL", "http://localhost")
os.environ.setdefault("APP_ROOT", "./approot")
os.environ.setdefault("GITHUB_APP_ID", "dummy-app-id")
os.environ.setdefault("GITHUB_APP_PRIVATE_KEY", "dummy-private-key")
os.environ.setdefault("OTTERDOG_CONFIG_OWNER", "dummy-owner")
os.environ.setdefault("OTTERDOG_CONFIG_REPO", "dummy-repo")
os.environ.setdefault("OTTERDOG_CONFIG_PATH", "dummy-path")
os.environ.setdefault("OTTERDOG_CONFIG_TOKEN", "dummy-config-token")
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "dummy-webhook-secret")

from otterdog.webapp import create_app
from otterdog.webapp.utils import current_utc_time


@pytest.fixture
def app():
    from otterdog.webapp.config import TestingConfig

    app = create_app(TestingConfig)

    # other setup can go here

    yield app

    # clean up / reset resources here


class FakeLeases:
    """
    The collection of the leases in MongoDB, supporting the queries of otterdog.webapp.lease: an update or a
    deletion of the document of a key matching the given fields and expression, and updates given as a pipeline,
    whose expressions are evaluated with the clock of MongoDB, `now`.

    As with motor, which runs them in threads, an operation lets other coroutines run, and goes on when the
    coroutine awaiting it is cancelled: an upsert completes after `upsert_delay` seconds. As with MongoDB, the
    insertion of an upsert follows the evaluation of its filter, a concurrent one may insert the key first.
    """

    def __init__(self) -> None:
        self.documents: dict[str, dict] = {}
        self.renewals = 0
        self.upsert_delay = 0.0
        self.now = current_utc_time

    async def update_one(self, query, update, upsert=False):
        return await asyncio.shield(self._update_one(query, update, upsert))

    async def find_one_and_update(self, query, update, upsert=False, return_document=False):
        assert return_document is True, "the document is expected as it is after the update"
        await asyncio.shield(self._update_one(query, update, upsert))
        return dict(self.documents[query["_id"]]) if query["_id"] in self.documents else None

    async def _update_one(self, query, update, upsert):
        from pymongo.errors import DuplicateKeyError

        await asyncio.sleep(self.upsert_delay if upsert else 0)

        document = self.documents.get(query["_id"])
        if document is not None and _matches(document, query, self.now()):
            self._apply(document, update)
            # the confirmation of a claim is not a renewal
            if not upsert and "$expr" not in query:
                self.renewals += 1
            return SimpleNamespace(matched_count=1)

        if upsert:
            await asyncio.sleep(0)
            if query["_id"] in self.documents:
                raise DuplicateKeyError(f"E11000 duplicate key error, dup key: {{ _id: '{query['_id']}' }}")
            self.documents[query["_id"]] = self._apply({"_id": query["_id"]}, update)

        return SimpleNamespace(matched_count=0)

    def _apply(self, document: dict, update) -> dict:
        now = self.now()
        for stage in update if isinstance(update, list) else [update]:
            document.update({field: _evaluate(value, document, now) for field, value in stage["$set"].items()})
        return document

    async def find_one(self, query):
        await asyncio.sleep(0)

        document = self.documents.get(query["_id"])
        return dict(document) if document is not None and _matches(document, query, self.now()) else None

    async def delete_one(self, query):
        await asyncio.sleep(0)

        document = self.documents.get(query["_id"])
        if document is not None and _matches(document, query, self.now()):
            del self.documents[query["_id"]]


def _matches(document: dict, query: dict, now) -> bool:
    return all(
        _evaluate(value, document, now) if field == "$expr" else document[field] == value
        for field, value in query.items()
    )


def _evaluate(expression, document: dict, now):
    """Evaluates an aggregation expression, a missing field being null, which is lower than any value."""
    if expression == "$$NOW":
        return now
    if isinstance(expression, str) and expression.startswith("$"):
        return document.get(expression[1:])
    if not isinstance(expression, dict):
        return expression

    ((operator, arguments),) = expression.items()
    values = [_evaluate(x, document, now) for x in arguments]
    match operator:
        case "$add":
            return values[0] + timedelta(milliseconds=values[1])
        case "$max":
            return max(x for x in values if x is not None)
        case "$lte":
            return values[0] is None or values[0] <= values[1]
        case "$gt":
            return values[0] is not None and values[0] > values[1]
        case "$eq":
            return values[0] == values[1]
        case "$or":
            return any(values)
        case "$cond":
            return values[1] if values[0] else values[2]

    raise AssertionError(f"unexpected operator: {operator}")


@pytest.fixture
def fake_leases(monkeypatch):
    from otterdog.webapp import lease

    leases = FakeLeases()
    monkeypatch.setattr(lease, "_leases", lambda: leases)
    return leases
