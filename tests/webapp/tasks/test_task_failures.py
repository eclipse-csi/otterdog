#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from redis import exceptions as redis_exceptions

# imported through the webhook package, as importing the tasks first runs into an import cycle
from otterdog.webapp.webhook import (  # isort: skip
    ApplyChangesTask,
    CheckConfigurationInSyncTask,
    ValidatePullRequestTask,
)
from otterdog.providers.github.stats import RequestStatistics


@pytest.fixture
async def github(app, monkeypatch):
    rest_api = SimpleNamespace(
        pull_request=SimpleNamespace(get_pull_request=AsyncMock()),
        commit=SimpleNamespace(create_commit_status=AsyncMock()),
        statistics=RequestStatistics(),
        close=AsyncMock(),
    )
    service = SimpleNamespace(
        create_task=AsyncMock(), schedule_task=AsyncMock(), finish_task=AsyncMock(), fail_task=AsyncMock()
    )
    for name, function in vars(service).items():
        monkeypatch.setattr(f"otterdog.webapp.tasks.{name}", function)

    async with app.app_context():
        yield SimpleNamespace(rest_api=rest_api, service=service, monkeypatch=monkeypatch)


def _redis_fails_once(github) -> Exception:
    """The installation token can not be retrieved once, as when Redis drops the connection."""
    error = redis_exceptions.ConnectionError("Error while reading from valkey:6379 : (113, 'No route to host')")
    get_rest_api = AsyncMock(side_effect=[error, github.rest_api, github.rest_api])
    github.monkeypatch.setattr("otterdog.webapp.tasks.get_rest_api_for_installation", get_rest_api)
    return error


def _github_fails(github) -> Exception:
    """GitHub does not return the pull request."""
    error = RuntimeError("failed retrieving pull request")
    github.rest_api.pull_request.get_pull_request.side_effect = error
    github.monkeypatch.setattr(
        "otterdog.webapp.tasks.get_rest_api_for_installation", AsyncMock(return_value=github.rest_api)
    )
    return error


def _assert_recorded_as_failed_with(github, error: Exception) -> None:
    github.service.fail_task.assert_awaited_once()
    assert github.service.fail_task.await_args.args[1] is error
    github.service.finish_task.assert_not_awaited()


def _logged_errors(caplog) -> list[BaseException]:
    return [record.exc_info[1] for record in caplog.records if record.levelno >= logging.ERROR and record.exc_info]


@pytest.mark.parametrize("task_type", [ValidatePullRequestTask, CheckConfigurationInSyncTask])
@pytest.mark.parametrize("fail", [_redis_fails_once, _github_fails], ids=["redis", "github"])
async def test_failure_before_retrieving_the_pull_request_is_recorded(github, task_type, fail, caplog):
    error = fail(github)

    # requested by a comment, the task only knows the number of the pull request
    task = task_type(1, "org", ".otterdog", 10)
    task.schedule_automerge_task = Mock()

    assert await task.execute() is error

    # there is no commit to report the failure on, which is not attempted: it would log an error of its own
    github.rest_api.commit.create_commit_status.assert_not_awaited()
    assert _logged_errors(caplog) == [error]
    _assert_recorded_as_failed_with(github, error)


async def test_apply_failing_before_retrieving_the_pull_request_is_recorded(github):
    error = _redis_fails_once(github)

    # requested by a comment, the task only knows the number of the pull request
    task = ApplyChangesTask(1, "org", ".otterdog", 10, "admin")

    assert await task.execute() is error
    _assert_recorded_as_failed_with(github, error)


@pytest.mark.parametrize("task_type", [ValidatePullRequestTask, CheckConfigurationInSyncTask])
async def test_task_whose_failure_cannot_be_reported_is_recorded(github, task_type):
    """Redis stays unavailable: neither the pending status nor the failure status can be created."""
    error = redis_exceptions.ConnectionError("Error while reading from valkey:6379 : (113, 'No route to host')")
    github.monkeypatch.setattr("otterdog.webapp.tasks.get_rest_api_for_installation", AsyncMock(side_effect=error))

    # triggered by a webhook, the task knows the pull request
    pull_request = SimpleNamespace(number=10, head=SimpleNamespace(sha="a" * 40))
    task = task_type(1, "org", ".otterdog", pull_request)
    task.schedule_automerge_task = Mock()

    assert await task.execute() is error
    _assert_recorded_as_failed_with(github, error)


async def test_sync_check_triggered_by_a_webhook_reports_its_failure_on_the_commit(github):
    """The installation token can not be read at first, the pull request is known all the same."""
    error = _redis_fails_once(github)

    pull_request = SimpleNamespace(number=10, head=SimpleNamespace(sha="a" * 40))
    task = CheckConfigurationInSyncTask(1, "org", ".otterdog", pull_request)

    assert await task.execute() is error

    github.rest_api.commit.create_commit_status.assert_awaited_once()
    assert github.rest_api.commit.create_commit_status.await_args.args[2:4] == ("a" * 40, "failure")
    _assert_recorded_as_failed_with(github, error)
