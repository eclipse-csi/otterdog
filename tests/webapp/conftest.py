#  *******************************************************************************
#  Copyright (c) 2024 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import asyncio
import os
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
    deletion of the document of a key matching the given fields, where `$lte` compares a field to a value and
    `$or` matches any of its conditions.

    As with motor, which runs them in threads, an operation lets other coroutines run, and goes on when the
    coroutine awaiting it is cancelled: an upsert completes after `upsert_delay` seconds. As with MongoDB, the
    insertion of an upsert follows the evaluation of its filter, a concurrent one may insert the key first.
    """

    def __init__(self) -> None:
        self.documents: dict[str, dict] = {}
        self.renewals = 0
        self.upsert_delay = 0.0

    async def update_one(self, query, update, upsert=False):
        return await asyncio.shield(self._update_one(query, update, upsert))

    async def _update_one(self, query, update, upsert):
        from pymongo.errors import DuplicateKeyError

        await asyncio.sleep(self.upsert_delay if upsert else 0)

        document = self.documents.get(query["_id"])
        if document is not None and _matches(document, query):
            document.update(update["$set"])
            if not upsert:
                self.renewals += 1
            return SimpleNamespace(matched_count=1)

        if upsert:
            await asyncio.sleep(0)
            if query["_id"] in self.documents:
                raise DuplicateKeyError(f"E11000 duplicate key error, dup key: {{ _id: '{query['_id']}' }}")
            self.documents[query["_id"]] = {"_id": query["_id"], **update["$set"]}

        return SimpleNamespace(matched_count=0)

    async def find_one(self, query):
        await asyncio.sleep(0)

        document = self.documents.get(query["_id"])
        return dict(document) if document is not None and _matches(document, query) else None

    async def delete_one(self, query):
        await asyncio.sleep(0)

        document = self.documents.get(query["_id"])
        if document is not None and _matches(document, query):
            del self.documents[query["_id"]]


def _matches(document: dict, query: dict) -> bool:
    for field, condition in query.items():
        if field == "$or":
            if not any(_matches(document, alternative) for alternative in condition):
                return False
        elif isinstance(condition, dict):
            ((operator, value),) = condition.items()
            assert operator == "$lte", f"unexpected operator: {operator}"
            if document[field] > value:
                return False
        elif document[field] != condition:
            return False

    return True


@pytest.fixture
def fake_leases(monkeypatch):
    from otterdog.webapp import lease

    leases = FakeLeases()
    monkeypatch.setattr(lease, "_leases", lambda: leases)
    return leases
