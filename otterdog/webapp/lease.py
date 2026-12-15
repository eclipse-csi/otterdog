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
from logging import getLogger
from typing import TYPE_CHECKING
from uuid import uuid4

import pymongo
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from otterdog.webapp import mongo
from otterdog.webapp.db.models import LeaseModel

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from typing import Any

    from motor.motor_asyncio import AsyncIOMotorCollection

logger = getLogger(__name__)

# MongoDB may never answer a claim, a renewal or a release, which then gives up rather than hold back the work
# that waits for it
_TIMEOUT_IN_SECONDS = 10.0


def _leases() -> AsyncIOMotorCollection:
    return mongo.odm.get_collection(LeaseModel)


class Lease:
    """
    Claim on some work, held by at most one worker process of the webapp at a time.

    It is kept in MongoDB, which persists it, rather than in Redis, whose data may be lost when it
    restarts: another worker could then start the same work while its holder still runs it.

    It expires after ttl seconds unless renewed, so that a worker disappearing while holding it does
    not keep it forever. MongoDB sets and compares the expiry with its own clock, as it executes a claim
    or a renewal: neither the clocks of the workers nor the time a request took to reach it matter.

    A claim that MongoDB does not answer in time is given up, yet MongoDB may still execute it later. A lease is
    thus first claimed for a short while only, then confirmed for its whole duration: a claim that was given up
    holds back the other workers for that short while at most.
    """

    def __init__(self, key: str, ttl: int) -> None:
        self.key = key
        self.ttl = ttl
        self._token = uuid4().hex
        self._lost = False

    async def acquire(self) -> bool:
        """
        Claims the lease, and returns whether it is held: it is not while another worker holds it. Fails with a
        TimeoutError if MongoDB does not answer: the claim is given up, whether another worker holds the lease is
        then unknown.
        """
        # takes over an expired lease or creates a missing one, whose fields are missing and thus compare as
        # expired, while a lease that another worker holds is left as it is, and one already claimed through
        # this instance is extended
        free = {"$or": [{"$lte": ["$expires_at", "$$NOW"]}, {"$eq": ["$token", self._token]}]}
        # long enough for its confirmation, which shares the deadline of the claim, to find it still claimed
        claimed_until = {"$add": ["$$NOW", 2 * self._seconds() * 1000]}
        try:
            async with self._deadline():
                try:
                    lease = await _leases().find_one_and_update(
                        {"_id": self.key},
                        [
                            {
                                "$set": {
                                    "token": {"$cond": [free, self._token, "$token"]},
                                    "expires_at": {"$cond": [free, claimed_until, "$expires_at"]},
                                }
                            }
                        ],
                        upsert=True,
                        return_document=ReturnDocument.AFTER,
                    )
                    held = lease["token"] == self._token
                except DuplicateKeyError:
                    # created meanwhile, by another worker, or by a concurrent call through this instance: the lease
                    # is then held all the same
                    held = await _leases().find_one({"_id": self.key, "token": self._token}) is not None

                if held:
                    held = await self._confirm()
        except TimeoutError:
            # the reply to a claim may take long, e.g. while MongoDB fails over: the lease is given up, as it may
            # expire, and another worker take it over, before it is first renewed
            logger.warning("the lease '%s' was claimed too slowly to be held safely, giving it up", self.key)
            await self.release()
            raise

        if not held:
            return False

        self._lost = False
        return True

    async def _confirm(self) -> bool:
        # never extends a claim that expired: executed late, it would otherwise bring back a lease given up
        result = await _leases().update_one(
            {"_id": self.key, "token": self._token, "$expr": {"$gt": ["$expires_at", "$$NOW"]}},
            [{"$set": {"expires_at": self._expiry()}}],
        )
        return result.matched_count == 1

    async def renew(self) -> bool:
        """
        Extends the lease, and returns whether it is still held. Fails with a TimeoutError if MongoDB does not answer.

        A lease that MongoDB removed once expired is lost for good, as one that another worker took over, while
        the work it protects goes on: a renewal never claims a lease, as one completing late, e.g. after a
        cancellation, which does not stop the thread in which motor runs it, would otherwise claim again a lease
        that was released meanwhile.
        """
        if self._lost:
            return False

        # renewals may reach MongoDB out of order, none moves the expiry backward
        async with self._deadline():
            result = await _leases().update_one(
                {"_id": self.key, "token": self._token},
                [{"$set": {"expires_at": {"$max": ["$expires_at", self._expiry()]}}}],
            )
        if result.matched_count == 1:
            return True

        self._lost = True
        logger.warning("the lease '%s' is not held anymore, it expired or has been released", self.key)
        return False

    async def release(self) -> None:
        try:
            async with self._deadline():
                # a lease that has been taken over is left to its new holder
                await _leases().delete_one({"_id": self.key, "token": self._token})
        except TimeoutError:
            # the work it protected is done, and does not wait any longer
            logger.warning("could not release the lease '%s', which is left to expire", self.key)
        finally:
            # MongoDB may still execute this release, or the claim it gives up, later: neither applies to the lease
            # claimed again through this instance, e.g. by a caller that retries
            self._token = uuid4().hex

    @asynccontextmanager
    async def held(self) -> AsyncIterator[None]:
        """Keeps the acquired lease renewed while the block runs, and releases it afterward."""
        renewal = asyncio.create_task(self._keep_renewed())
        try:
            yield
        finally:
            # a renewal in progress is not waited for, as MongoDB may never answer it: completing late, it
            # does not claim the lease again
            renewal.cancel()
            try:
                await asyncio.wait([renewal])
            finally:
                # the lease is released even if cancelled meanwhile, e.g. as the webapp shuts down
                await self.release()

    @asynccontextmanager
    async def _deadline(self) -> AsyncIterator[None]:
        """Fails with a TimeoutError the operations of the block that MongoDB does not answer in time."""
        seconds = self._seconds()
        try:
            # motor runs an operation in a thread of a pool shared by the whole webapp: the timeout of pymongo ends
            # the operation itself, whereas the one of asyncio only ends the wait for it, leaving its thread blocked
            with pymongo.timeout(seconds):
                async with asyncio.timeout(seconds):
                    yield
        except PyMongoError as ex:
            if not ex.timeout:
                raise
            raise TimeoutError(f"no answer of MongoDB within {seconds}s") from ex

    def _seconds(self) -> float:
        return min(_TIMEOUT_IN_SECONDS, self.ttl / 3)

    def _expiry(self) -> dict[str, Any]:
        # evaluated by MongoDB when it executes the update
        return {"$add": ["$$NOW", self.ttl * 1000]}

    async def _keep_renewed(self) -> None:
        while True:
            await asyncio.sleep(self.ttl / 3)

            try:
                if not await self.renew():
                    return
            except Exception as ex:
                # the lease expires if it can not be renewed anymore, the work it protects goes on
                logger.warning("could not renew the lease '%s': %r", self.key, ex)
