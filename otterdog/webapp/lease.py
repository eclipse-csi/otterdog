#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
from logging import getLogger
from typing import TYPE_CHECKING
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from otterdog.webapp import mongo
from otterdog.webapp.db.models import LeaseModel
from otterdog.webapp.utils import current_utc_time

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import datetime

    from motor.motor_asyncio import AsyncIOMotorCollection

logger = getLogger(__name__)


def _leases() -> AsyncIOMotorCollection:
    return mongo.odm.get_collection(LeaseModel)


class Lease:
    """
    Claim on some work, held by at most one worker process of the webapp at a time.

    It is kept in MongoDB, which persists it, rather than in Redis, whose data may be lost when it
    restarts: another worker could then start the same work while its holder still runs it.

    It expires after ttl seconds unless renewed, so that a worker disappearing while holding it does
    not keep it forever. Each worker compares the expiry to its own clock, a skew of a few seconds
    between them does not matter.
    """

    def __init__(self, key: str, ttl: int) -> None:
        self.key = key
        self.ttl = ttl
        self._token = uuid4().hex
        self._lost = False

    async def acquire(self) -> bool:
        loop = asyncio.get_running_loop()
        started = loop.time()
        now = current_utc_time()
        try:
            # takes over an expired lease or creates a missing one: the filter does not match a lease that
            # another worker holds, and the insertion that the upsert then attempts fails on its key, while
            # a lease already claimed through this instance is matched
            await _leases().update_one(
                {"_id": self.key, "$or": [{"expires_at": {"$lte": now}}, {"token": self._token}]},
                {"$set": {"token": self._token, "expires_at": self._expiry(now)}},
                upsert=True,
            )
        except DuplicateKeyError:
            # created after the filter was evaluated, by another worker, or by a concurrent call through this
            # instance: the lease is then held all the same
            if await _leases().find_one({"_id": self.key, "token": self._token}) is None:
                return False

        # the expiry was set before a claim that took long, e.g. while MongoDB fails over: the lease is given up
        # if it may expire, and another worker take it over, before it is first renewed
        if loop.time() - started >= self.ttl / 3:
            logger.warning("the lease '%s' was claimed too slowly to be held safely, giving it up", self.key)
            await self.release()
            return False

        self._lost = False
        return True

    async def renew(self) -> bool:
        """
        Extends the lease, and returns whether it is still held.

        A lease that MongoDB removed once expired is lost for good, as one that another worker took over, while
        the work it protects goes on: a renewal never claims a lease, as one completing late, e.g. after a
        cancellation, which does not stop the thread in which motor runs it, would otherwise claim again a lease
        that was released meanwhile.
        """
        if self._lost:
            return False

        result = await _leases().update_one(
            {"_id": self.key, "token": self._token},
            {"$set": {"expires_at": self._expiry(current_utc_time())}},
        )
        if result.matched_count == 1:
            return True

        self._lost = True
        logger.warning("the lease '%s' is not held anymore, it expired or has been released", self.key)
        return False

    async def release(self) -> None:
        # a lease that has been taken over is left to its new holder
        await _leases().delete_one({"_id": self.key, "token": self._token})

    @asynccontextmanager
    async def held(self) -> AsyncIterator[None]:
        """Keeps the acquired lease renewed while the block runs, and releases it afterward."""
        done = asyncio.Event()
        renewal = asyncio.create_task(self._keep_renewed(done))
        try:
            yield
        finally:
            # the lease is released even if cancelled meanwhile, e.g. as the webapp shuts down
            done.set()
            try:
                await renewal
            finally:
                await self.release()

    def _expiry(self, now: datetime) -> datetime:
        return now + timedelta(seconds=self.ttl)

    async def _keep_renewed(self, done: asyncio.Event) -> None:
        while True:
            try:
                await asyncio.wait_for(done.wait(), timeout=self.ttl / 3)
                return
            except TimeoutError:
                pass

            try:
                if not await self.renew():
                    return
            except Exception as ex:
                # the lease expires if it can not be renewed anymore, the work it protects goes on
                logger.warning("could not renew the lease '%s': %r", self.key, ex)
