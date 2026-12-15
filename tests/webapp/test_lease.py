#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import asyncio
from datetime import timedelta
from unittest import mock

import pytest

from otterdog.webapp.db.models import LeaseModel
from otterdog.webapp.lease import Lease
from otterdog.webapp.utils import current_utc_time


def _expire(fake_leases, key: str = "key") -> None:
    fake_leases.documents[key]["expires_at"] = current_utc_time() - timedelta(seconds=1)


async def test_a_lease_is_held_by_a_single_holder(fake_leases):
    first = Lease("key", 300)
    second = Lease("key", 300)

    assert await first.acquire() is True
    assert await second.acquire() is False

    expires_in = fake_leases.documents["key"]["expires_at"] - current_utc_time()
    assert timedelta(seconds=299) < expires_in <= timedelta(seconds=300)

    await first.release()

    assert await second.acquire() is True


async def test_an_expired_lease_is_taken_over(fake_leases):
    """Its holder disappeared without releasing it."""
    first = Lease("key", 300)
    second = Lease("key", 300)
    await first.acquire()
    _expire(fake_leases)

    assert await second.acquire() is True
    assert fake_leases.documents["key"]["token"] == second._token


async def test_the_expiry_of_a_lease_is_set_with_the_clock_of_mongodb(fake_leases):
    """As MongoDB executes a claim or a renewal, whatever the clock of the worker and the time its request took."""
    ahead = timedelta(hours=1)
    fake_leases.now = lambda: current_utc_time() + ahead
    lease = Lease("key", 300)

    assert await lease.acquire() is True
    expires_in = fake_leases.documents["key"]["expires_at"] - current_utc_time()
    assert ahead + timedelta(seconds=299) < expires_in <= ahead + timedelta(seconds=300)

    ahead = timedelta(hours=2)
    assert await lease.renew() is True
    expires_in = fake_leases.documents["key"]["expires_at"] - current_utc_time()
    assert ahead + timedelta(seconds=299) < expires_in <= ahead + timedelta(seconds=300)

    # an expired lease is one for MongoDB
    assert await Lease("key", 300).acquire() is False


async def test_a_renewal_does_not_move_the_expiry_backward(fake_leases):
    """Renewals sent concurrently, as by the refresh of the pull request statistics, may reach MongoDB out of order."""
    lease = Lease("key", 300)
    await lease.acquire()
    later = current_utc_time() + timedelta(hours=1)
    fake_leases.documents["key"]["expires_at"] = later

    assert await lease.renew() is True
    assert fake_leases.documents["key"]["expires_at"] == later


async def test_a_lease_claimed_too_slowly_is_given_up(fake_leases):
    """
    The reply to its claim took long, e.g. while MongoDB fails over: it may expire, and another worker take it over,
    before its holder first renews it.
    """
    slow = Lease("key", 0.3)
    other = Lease("key", 300)
    fake_leases.upsert_delay = 0.2

    # not reported as held by another worker
    with pytest.raises(TimeoutError):
        await slow.acquire()
    assert "key" not in fake_leases.documents

    fake_leases.upsert_delay = 0
    assert await other.acquire() is True


async def test_a_lease_whose_claim_was_answered_too_late_is_released(fake_leases, monkeypatch):
    """MongoDB executed the claim in time, unlike its reply: the lease given up does not hold back the other workers."""
    lease = Lease("key", 0.3)
    find_one_and_update = fake_leases.find_one_and_update

    async def answered_late(*args, **kwargs):
        document = await find_one_and_update(*args, **kwargs)
        await asyncio.sleep(0.2)
        return document

    monkeypatch.setattr(fake_leases, "find_one_and_update", answered_late)

    with pytest.raises(TimeoutError):
        await lease.acquire()
    assert "key" not in fake_leases.documents


async def test_a_claim_executed_after_it_was_given_up_does_not_hold_the_lease_for_long(fake_leases, monkeypatch):
    """
    MongoDB may execute a claim once its deadline has passed, when nobody releases the lease anymore: it is claimed
    for a short while only, rather than for its whole duration, 5 minutes for a check of the blueprints.
    """
    from otterdog.webapp import lease as lease_module

    monkeypatch.setattr(lease_module, "_TIMEOUT_IN_SECONDS", 0.05)
    given_up = Lease("key", 300)
    other = Lease("key", 300)
    token = given_up._token
    fake_leases.upsert_delay = 0.1

    with pytest.raises(TimeoutError):
        await given_up.acquire()
    assert "key" not in fake_leases.documents

    # the claim is executed all the same
    await asyncio.sleep(0.1)
    assert fake_leases.documents["key"]["token"] == token
    assert fake_leases.documents["key"]["expires_at"] - current_utc_time() < timedelta(seconds=1)

    fake_leases.upsert_delay = 0
    await asyncio.sleep(0.15)
    assert await other.acquire() is True
    assert fake_leases.documents["key"]["expires_at"] - current_utc_time() > timedelta(seconds=299)

    # nor does its confirmation, executed late as well, extend a claim that expired
    given_up._token = token
    assert await given_up._confirm() is False
    assert fake_leases.documents["key"]["token"] == other._token


async def test_the_release_of_a_claim_given_up_does_not_drop_the_lease_claimed_again(fake_leases, monkeypatch):
    """
    MongoDB may execute late the release that follows a claim given up, as the claim itself: a caller that claims
    the lease again through the same instance, as an update of the auto-merge status does, must keep it.
    """
    from otterdog.webapp import lease as lease_module

    monkeypatch.setattr(lease_module, "_TIMEOUT_IN_SECONDS", 0.05)
    lease = Lease("key", 300)
    find_one_and_update = fake_leases.find_one_and_update
    delete_one = fake_leases.delete_one

    async def never_answered(query, update, upsert=False, return_document=False):
        await asyncio.Event().wait()

    async def executed_late(query):
        async def delete() -> None:
            await asyncio.sleep(0.15)
            await delete_one(query)

        await asyncio.shield(delete())

    monkeypatch.setattr(fake_leases, "find_one_and_update", never_answered)
    monkeypatch.setattr(fake_leases, "delete_one", executed_late)
    with pytest.raises(TimeoutError):
        await lease.acquire()

    monkeypatch.setattr(fake_leases, "find_one_and_update", find_one_and_update)
    assert await lease.acquire() is True

    # the release of the first claim is executed
    await asyncio.sleep(0.2)
    assert "key" in fake_leases.documents
    assert await lease.renew() is True


async def test_a_claim_left_unanswered_is_given_up(fake_leases, monkeypatch):
    """MongoDB may never answer: the work that claims the lease, e.g. the request of a check, would never end."""

    async def never_answered(query, update, upsert=False, return_document=False):
        await asyncio.Event().wait()

    lease = Lease("key", 0.3)
    monkeypatch.setattr(fake_leases, "find_one_and_update", never_answered)

    claim = asyncio.create_task(lease.acquire())
    done, _ = await asyncio.wait([claim], timeout=2)
    claim.cancel()

    assert done == {claim}
    assert isinstance(claim.exception(), TimeoutError)


async def test_the_operations_are_bounded_by_pymongo(fake_leases):
    """
    Their timeout also ends the operation in the thread in which motor runs it, which would otherwise remain blocked,
    and reports it with an error of its own.
    """
    import pymongo
    from pymongo.errors import NetworkTimeout

    from otterdog.webapp import lease as lease_module

    lease = Lease("key", 300)

    with mock.patch.object(pymongo, "timeout", wraps=pymongo.timeout) as timeout:
        assert await lease.acquire() is True
        assert await lease.renew() is True
        await lease.release()

    assert timeout.call_args_list == [mock.call(lease_module._TIMEOUT_IN_SECONDS)] * 3

    async def timed_out(*args, **kwargs):
        raise NetworkTimeout("timed out")

    await lease.acquire()
    other = Lease("other", 300)
    with (
        mock.patch.object(fake_leases, "find_one_and_update", timed_out),
        mock.patch.object(fake_leases, "update_one", timed_out),
        mock.patch.object(fake_leases, "delete_one", timed_out),
    ):
        with pytest.raises(TimeoutError):
            await other.acquire()
        with pytest.raises(TimeoutError):
            await lease.renew()
        # left to expire
        await lease.release()


async def test_an_error_of_mongodb_other_than_a_timeout_is_raised(fake_leases):
    """Taken as a timeout, it would pass for a MongoDB that is only slow to answer, and a release would ignore it."""
    from pymongo.errors import OperationFailure

    async def failed(*args, **kwargs):
        raise OperationFailure("not authorized", 13)

    lease = Lease("key", 300)
    await lease.acquire()
    other = Lease("other", 300)

    with (
        mock.patch.object(fake_leases, "find_one_and_update", failed),
        mock.patch.object(fake_leases, "update_one", failed),
        mock.patch.object(fake_leases, "delete_one", failed),
    ):
        with pytest.raises(OperationFailure):
            await other.acquire()
        with pytest.raises(OperationFailure):
            await lease.renew()
        with pytest.raises(OperationFailure):
            await lease.release()


async def test_a_lease_is_only_renewed_and_released_by_its_holder(fake_leases):
    """The lease of a stalled holder may have expired and been taken over meanwhile."""
    stalled = Lease("key", 300)
    holder = Lease("key", 300)
    await stalled.acquire()
    _expire(fake_leases)
    await holder.acquire()

    assert await stalled.renew() is False
    await stalled.release()

    assert fake_leases.documents["key"]["token"] == holder._token
    assert fake_leases.renewals == 0


async def test_an_expired_lease_that_nobody_took_over_is_lost(fake_leases):
    """MongoDB removed it once expired, while its holder stalled: a renewal never claims a lease."""
    lease = Lease("key", 300)
    await lease.acquire()
    del fake_leases.documents["key"]

    assert await asyncio.gather(*(lease.renew() for _ in range(10))) == [False] * 10
    assert "key" not in fake_leases.documents


async def test_a_renewal_after_the_release_does_not_claim_the_lease_again(fake_leases):
    """A renewal may complete late, e.g. one that was cancelled, which does not stop the thread in which motor runs it."""
    lease = Lease("key", 300)
    await lease.acquire()
    await lease.release()

    assert await lease.renew() is False
    assert "key" not in fake_leases.documents


async def test_a_renewal_left_unanswered_fails(fake_leases, monkeypatch):
    """MongoDB may never answer: the work that renews its lease as it progresses would otherwise never end."""

    async def never_answered(query, update, upsert=False):
        await asyncio.Event().wait()

    lease = Lease("key", 0.3)
    await lease.acquire()
    monkeypatch.setattr(fake_leases, "update_one", never_answered)

    renewal = asyncio.create_task(lease.renew())
    done, _ = await asyncio.wait([renewal], timeout=2)
    renewal.cancel()

    assert done == {renewal}
    assert isinstance(renewal.exception(), TimeoutError)


async def test_a_release_left_unanswered_does_not_hold_back_the_work(fake_leases, monkeypatch, caplog):
    """MongoDB may never answer: the work that is done ends, e.g. the request of a check, and the lease expires."""

    async def never_answered(query):
        await asyncio.Event().wait()

    lease = Lease("key", 0.3)
    await lease.acquire()
    monkeypatch.setattr(fake_leases, "delete_one", never_answered)

    async def hold() -> None:
        async with lease.held():
            pass

    holder = asyncio.create_task(hold())
    done, _ = await asyncio.wait([holder], timeout=2)
    holder.cancel()

    assert done == {holder}
    assert holder.exception() is None
    assert "could not release the lease 'key', which is left to expire" in caplog.text


async def test_a_held_lease_is_renewed_and_released_afterward(fake_leases):
    lease = Lease("key", 1)
    await lease.acquire()

    async with lease.held():
        await asyncio.sleep(0.45)
        assert fake_leases.renewals == 1

    assert "key" not in fake_leases.documents

    # the renewal stopped along with the block
    await asyncio.sleep(0.4)
    assert fake_leases.renewals == 1


async def test_a_held_lease_is_renewed_again_after_a_failed_renewal(fake_leases, monkeypatch):
    """MongoDB may be unavailable for a while: the lease only expires if it cannot be renewed anymore."""
    from pymongo.errors import AutoReconnect

    lease = Lease("key", 0.3)
    await lease.acquire()
    update_one = fake_leases.update_one
    renewed = asyncio.Event()
    attempts = 0

    async def fails_once(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise AutoReconnect("connection closed")

        result = await update_one(*args, **kwargs)
        renewed.set()
        return result

    monkeypatch.setattr(fake_leases, "update_one", fails_once)

    async with lease.held():
        async with asyncio.timeout(2):
            await renewed.wait()

    assert fake_leases.renewals == 1


async def test_a_held_lease_is_no_longer_renewed_once_taken_over(fake_leases):
    lease = Lease("key", 1)
    other = Lease("key", 1)
    await lease.acquire()

    with mock.patch.object(lease, "renew", wraps=lease.renew) as renew:
        async with lease.held():
            _expire(fake_leases)
            await other.acquire()

            await asyncio.sleep(0.8)

    # the first renewal found the lease taken over, there was none afterward
    assert renew.await_count == 1
    # nor did the release drop the lease of the other holder
    assert fake_leases.documents["key"]["token"] == other._token


async def test_a_held_lease_cancelled_twice_is_released(fake_leases):
    """
    As the webapp shuts down, quart cancels the background tasks still running a second time: the renewal in
    progress, of a lease that MongoDB removed once expired, must not leave a lease behind.
    """
    lease = Lease("key", 0.3)
    await lease.acquire()
    completed = asyncio.Event()

    async def hold() -> None:
        async with lease.held():
            del fake_leases.documents["key"]
            # the renewal starts at 0.1s
            await asyncio.sleep(0.15)
            completed.set()

    holder = asyncio.create_task(hold())
    await completed.wait()
    holder.cancel()
    await asyncio.sleep(0.01)
    holder.cancel()

    with pytest.raises(asyncio.CancelledError):
        await holder

    # leaves the time to complete to an operation that the cancellation did not wait for
    await asyncio.sleep(0.3)
    assert "key" not in fake_leases.documents


async def test_a_held_lease_cancelled_again_while_its_renewal_stops_is_released(fake_leases):
    """The second cancellation, as when the webapp shuts down, comes before the lease is released."""
    lease = Lease("key", 300)
    await lease.acquire()
    held = asyncio.Event()

    async def hold() -> None:
        async with lease.held():
            held.set()
            await asyncio.Event().wait()

    holder = asyncio.create_task(hold())
    await held.wait()

    holder.cancel()
    # the block is left, and waits for its renewal to stop
    await asyncio.sleep(0)
    holder.cancel()

    with pytest.raises(asyncio.CancelledError):
        await holder

    assert "key" not in fake_leases.documents


async def test_a_held_lease_does_not_wait_for_a_renewal_left_unanswered(fake_leases):
    """MongoDB may never answer a renewal: the work that completed meanwhile still ends, and releases its lease."""
    lease = Lease("key", 300)
    await lease.acquire()
    renewing = asyncio.Event()

    async def renew() -> bool:
        renewing.set()
        await asyncio.Event().wait()
        return True

    with mock.patch.object(lease, "renew", renew), mock.patch.object(lease, "ttl", 0.03):
        async with asyncio.timeout(2):
            async with lease.held():
                await renewing.wait()

    assert "key" not in fake_leases.documents


async def test_a_held_lease_is_released_when_the_block_fails(fake_leases):
    lease = Lease("key", 300)
    await lease.acquire()

    async def fail_while_held() -> None:
        async with lease.held():
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await fail_while_held()

    assert "key" not in fake_leases.documents


def test_the_leases_that_expired_are_removed_by_mongodb():
    (index,) = LeaseModel.__indexes__()

    assert index.document["key"] == {"expires_at": 1}
    assert index.document["expireAfterSeconds"] == 0
