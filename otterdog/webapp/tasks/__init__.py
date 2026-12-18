#  *******************************************************************************
#  Copyright (c) 2023-2024 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from __future__ import annotations

import contextlib
from abc import ABC, abstractmethod
from functools import cached_property
from logging import Logger, getLogger
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar

import aiofiles
import aiofiles.os
from quart import current_app

from otterdog.config import OrganizationConfig
from otterdog.providers.github.exception import GitHubException
from otterdog.providers.github.stats import RequestStatistics
from otterdog.utils import unwrap
from otterdog.webapp.db.service import (
    create_task,
    fail_task,
    finish_task,
    get_installation,
    schedule_task,
)
from otterdog.webapp.utils import (
    get_graphql_api_for_installation,
    get_rest_api_for_installation,
    get_temporary_base_directory,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable

    from otterdog.providers.github import GitHubProvider
    from otterdog.providers.github.graphql import GraphQLClient
    from otterdog.providers.github.rest import RestApi
    from otterdog.webapp.db.models import InstallationModel, TaskModel

T = TypeVar("T")


class Task(ABC, Generic[T]):
    @cached_property
    def logger(self) -> Logger:
        return getLogger(__name__)

    def create_task_model(self) -> TaskModel | None:
        return None

    async def __call__(self, *args, **kwargs):
        await self.execute()

    async def execute(self) -> T | None:
        self.logger.debug(f"executing task '{self!r}'")

        task_model = self.create_task_model()
        if task_model is not None:
            await create_task(task_model)

        task_result: Any = None

        try:
            if await self._pre_execute() is True:
                if task_model is not None:
                    await schedule_task(task_model)

                result = await self._execute()
                await self._post_execute(result)
                task_result = result
        except Exception as ex:
            self.logger.exception(f"failed to execute task '{self!r}'", exc_info=ex)
            task_result = ex
            try:
                await self._post_execute(ex)
            except Exception as post_ex:
                # e.g. reporting a failure caused by an unavailable service, the task is recorded with its own error
                self.logger.exception(f"failed to report the failure of task '{self!r}'", exc_info=post_ex)
        finally:
            if task_model is not None:
                self._update_task_model(task_model)
                if isinstance(task_result, Exception):
                    await fail_task(task_model, task_result)
                else:
                    await finish_task(task_model)

            await self._cleanup()

        return task_result

    async def _pre_execute(self) -> bool:
        return True

    async def _post_execute(self, result_or_exception: T | Exception) -> None:
        pass

    def _update_task_model(self, task: TaskModel) -> None:
        pass

    @abstractmethod
    async def _execute(self) -> T:
        pass

    async def _cleanup(self) -> None:
        pass

    @abstractmethod
    def __repr__(self) -> str:
        pass


class InstallationBasedTask(Protocol):
    installation_id: int

    __rest_api: RestApi | None = None
    __graphql_api: GraphQLClient | None = None

    __rest_statistics: RequestStatistics | None = None
    __graphql_statistics: RequestStatistics | None = None

    @property
    async def rest_api(self) -> RestApi:
        if self.__rest_api is None:
            self.__rest_api = await get_rest_api_for_installation(self.installation_id)
        return self.__rest_api

    @property
    def rest_statistics(self) -> RequestStatistics:
        if self.__rest_statistics is None:
            self.__rest_statistics = RequestStatistics()
        return self.__rest_statistics

    @property
    def graphql_statistics(self) -> RequestStatistics:
        if self.__graphql_statistics is None:
            self.__graphql_statistics = RequestStatistics()
        return self.__graphql_statistics

    @property
    async def graphql_api(self) -> GraphQLClient:
        if self.__graphql_api is None:
            self.__graphql_api = await get_graphql_api_for_installation(self.installation_id)
        return self.__graphql_api

    def _merge_rest_statistics(self, other: RequestStatistics) -> None:
        self.rest_statistics.merge(other)

    def _merge_graphql_statistics(self, other: RequestStatistics) -> None:
        self.graphql_statistics.merge(other)

    def merge_statistics_from_provider(self, provider: GitHubProvider) -> None:
        self._merge_rest_statistics(provider.rest_api.statistics)
        self._merge_graphql_statistics(provider.graphql_client.statistics)

    def _update_task_model(self, task: TaskModel) -> None:
        if self.__rest_api is not None:
            self._merge_rest_statistics(self.__rest_api.statistics)

        if self.__graphql_api is not None:
            self._merge_graphql_statistics(self.__graphql_api.statistics)

        if self.rest_statistics.total_requests == 0:
            cache_stats = "rest: no requests"
        else:
            cache_stats = (
                f"rest: {self.rest_statistics.cached_responses}/{self.rest_statistics.total_requests} request(s) cached"
            )

        if self.rest_statistics.remaining_rate_limit != -1:
            rate_limit = f"rest: {self.rest_statistics.remaining_rate_limit}"
        else:
            rate_limit = "rest: N/A"

        if self.graphql_statistics.total_requests == 0:
            cache_stats += ",\ngraphql: no requests"
        else:
            cache_stats += f",\ngraphql: {self.graphql_statistics.total_requests} request(s)"

        if self.graphql_statistics.remaining_rate_limit != -1:
            rate_limit += f",\ngraphql: {self.graphql_statistics.remaining_rate_limit}"
        else:
            rate_limit += ",\ngraphql: N/A"

        task.cache_stats = cache_stats
        task.rate_limit_remaining = rate_limit

    # Ignore pycharm warning:
    # https://youtrack.jetbrains.com/issue/PY-66517/False-unexpected-argument-with-asynccontextmanager-defined-as-a-method
    @contextlib.asynccontextmanager
    async def get_organization_config(
        self,
        initialize_template: bool = True,
    ) -> AsyncIterator[OrganizationConfig]:
        installation = await get_installation(self.installation_id)
        if installation is None:
            raise RuntimeError(f"failed to find organization config for installation with id '{self.installation_id}'")

        rest_api = await self.rest_api

        base_dir = get_temporary_base_directory()
        async with aiofiles.tempfile.TemporaryDirectory(dir=base_dir) as work_dir:
            org_config = await get_organization_config(installation, unwrap(rest_api.token), base_dir, work_dir)

            if initialize_template:
                jsonnet_config = org_config.jsonnet_config
                await jsonnet_config.init_template()

            yield org_config

    async def minimize_outdated_comments(
        self,
        org_id: str,
        repo_name: str,
        pull_request_number: int,
        *matching_headers: str,
    ) -> None:
        graphql_api = await self.graphql_api
        comments = await graphql_api.get_issue_comments(org_id, repo_name, pull_request_number)
        for comment in comments:
            comment_id = comment["id"]
            body = comment["body"]
            is_minimized = comment["isMinimized"]

            if bool(is_minimized) is False and any(header in body for header in matching_headers):
                await graphql_api.minimize_comment(comment_id, "OUTDATED")

    async def comment_with_header_exists(
        self,
        org_id: str,
        repo_name: str,
        pull_request_number: int,
        matching_header: str,
    ):
        graphql_api = await self.graphql_api
        comments = await graphql_api.get_issue_comments(org_id, repo_name, pull_request_number)
        for comment in comments:
            body = comment["body"]
            is_minimized = comment["isMinimized"]

            if bool(is_minimized) is False and matching_header in body:
                return True

        return False

    async def has_required_approvals(self, org_id: str, repo_name: str, pull_request_number: int) -> bool:
        """Checks whether the pull request was approved by a team eligible for auto-merge."""
        logger = getLogger(__name__)

        rest_api = await self.rest_api
        reviews = await rest_api.pull_request.get_reviews(org_id, repo_name, str(pull_request_number))

        # the author of a review is null when the account has been deleted in the meantime
        approved_by_users = [x["user"]["login"] for x in reviews if x["state"] == "APPROVED" and x["user"] is not None]

        logger.debug(f"approved by users: {approved_by_users}")

        graphql_api = await self.graphql_api
        approved_by_teams: set[str] = set()
        for user_login in approved_by_users:
            teams = await graphql_api.get_team_membership(org_id, user_login)
            for team in teams:
                approved_by_teams.add(team["name"])

        logger.debug(f"approved by teams: {approved_by_teams}")

        return await contains_valid_team_for_approval(approved_by_teams, org_id)

    async def get_teams_of_member(self, org_id: str, user_login: str) -> list[str]:
        """
        Returns the teams of the user if they are an active member of the organization, no team otherwise.

        Raises a RuntimeError if the membership cannot be retrieved: only a 404 means that the user is not a member.
        """
        rest_api = await self.rest_api

        try:
            membership = await rest_api.team.get_membership(org_id, user_login)
            is_member = membership["state"] == "active" and membership["role"] in ("admin", "member")
        except RuntimeError as ex:
            cause = ex.__cause__
            if not isinstance(cause, GitHubException) or cause.status != 404:
                raise
            is_member = False

        if not is_member:
            return []

        graphql_api = await self.graphql_api
        team_data = await graphql_api.get_team_membership(org_id, user_login)
        return [team["name"] for team in team_data]

    def schedule_automerge_task(self, org_id: str, repo_name: str, pull_request_number: int) -> None:
        """Shows in the comment of the last validation whether the pull request can be auto-merged."""
        from .auto_merge_comment import AutoMergeCommentTask

        current_app.add_background_task(
            AutoMergeCommentTask(
                self.installation_id,
                org_id,
                repo_name,
                pull_request_number,
            )
        )

    async def _cleanup(self) -> None:
        if self.__rest_api is not None:
            await self.__rest_api.close()

        if self.__graphql_api is not None:
            await self.__graphql_api.close()


async def get_organization_config(
    org_model: InstallationModel, token: str, base_dir: str, work_dir: str
) -> OrganizationConfig:
    config = OrganizationConfig.of(
        unwrap(org_model.project_name),
        org_model.github_id,
        unwrap(org_model.config_repo),
        org_model.base_template,
        {"provider": "inmemory", "api_token": token},
        base_dir,
        work_dir,
    )

    # init_template does not create this directory for the default configuration packaged with otterdog
    await aiofiles.os.makedirs(config.jsonnet_config.org_dir, exist_ok=True)
    return config


async def _contains_approval_or_admin_team(teams: Iterable[str], org_id: str | None = None) -> bool:
    from otterdog.webapp.utils import contains_team_matching_approval_pattern, get_admin_teams

    admin_teams = await get_admin_teams(org_id)

    return await contains_team_matching_approval_pattern(teams, org_id) or any(x in admin_teams for x in teams)


async def contains_valid_team_for_approval(teams: Iterable[str], org_id: str | None = None) -> bool:
    """A review counts towards the required approvals when it comes from a member of the
    approval teams, or - same trust extended to authors auto-merging their own pull request -
    from a member of the admin teams."""
    return await _contains_approval_or_admin_team(teams, org_id)


async def contains_eligible_team_for_auto_merge(teams: Iterable[str], org_id: str | None = None) -> bool:
    """An author can auto-merge without any approval when they are a member of the approval
    teams or the admin teams."""
    return await _contains_approval_or_admin_team(teams, org_id)
