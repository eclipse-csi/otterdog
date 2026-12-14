#  *******************************************************************************
#  Copyright (c) 2024 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import json
from typing import Any

from otterdog.logging import get_logger
from otterdog.providers.github.exception import GitHubException

from . import RestApi, RestClient

_logger = get_logger(__name__)


class CommitStatusError(RuntimeError):
    """GitHub returned an unexpected response when writing a commit status."""

    def __init__(self, state: str, http_status: int, message: str) -> None:
        super().__init__(message)
        self.state = state
        self.http_status = http_status


class CommitClient(RestClient):
    def __init__(self, rest_api: RestApi):
        super().__init__(rest_api)

    async def get_commit(self, org_id: str, repo_name: str, ref: str) -> dict[str, Any]:
        _logger.debug("getting commit for ref '%s' from repo '%s/%s'", ref, org_id, repo_name)

        try:
            return await self.requester.request_json("GET", f"/repos/{org_id}/{repo_name}/commits/{ref}")
        except GitHubException as ex:
            raise RuntimeError(f"failed retrieving commit:\n{ex}") from ex

    async def get_latest_commit_for_path(
        self, org_id: str, repo_name: str, path: str, ref: str | None = None
    ) -> dict[str, Any] | None:
        """The latest commit changing a file, on a ref or on the default branch, None when no commit changed it."""
        _logger.debug("getting the latest commit changing '%s' in repo '%s/%s'", path, org_id, repo_name)

        params = {"path": path, "per_page": "1"}
        if ref is not None:
            params["sha"] = ref

        try:
            commits = await self.requester.request_json("GET", f"/repos/{org_id}/{repo_name}/commits", params=params)
        except GitHubException as ex:
            raise RuntimeError(f"failed retrieving the latest commit of '{path}':\n{ex}") from ex

        return commits[0] if commits else None

    async def compare_commits(self, org_id: str, repo_name: str, base: str, head: str) -> dict[str, Any]:
        """
        Compares two commits: the result tells how many commits of head are missing from base, and lists
        the files they changed since the merge base, up to 300 files.
        """
        _logger.debug("comparing '%s' with '%s' in repo '%s/%s'", base, head, org_id, repo_name)

        try:
            # only the number of commits and the changed files are used, the files are listed on the first page
            return await self.requester.request_json(
                "GET", f"/repos/{org_id}/{repo_name}/compare/{base}...{head}", params={"per_page": "1"}
            )
        except GitHubException as ex:
            raise RuntimeError(f"failed comparing '{base}' with '{head}':\n{ex}") from ex

    async def get_commit_statuses(self, org_id: str, repo_name: str, ref: str) -> list[dict[str, Any]]:
        _logger.debug("getting commit statuses for ref '%s' from repo '%s/%s'", ref, org_id, repo_name)

        try:
            return await self.requester.request_paged_json("GET", f"/repos/{org_id}/{repo_name}/commits/{ref}/statuses")
        except GitHubException as ex:
            raise RuntimeError(f"failed retrieving commit statuses:\n{ex}") from ex

    async def create_commit_status(
        self,
        org_id: str,
        repo_name: str,
        sha: str,
        state: str,
        context: str,
        description: str | None = None,
        target_url: str | None = None,
    ) -> None:
        _logger.debug("creating a commit status for sha '%s' in repo '%s/%s'", sha, org_id, repo_name)

        data = {"state": state, "target_url": target_url, "description": description, "context": context}
        status, body = await self.requester.request_raw(
            "POST", f"/repos/{org_id}/{repo_name}/statuses/{sha}", data=json.dumps(data)
        )

        if status != 201:
            raise CommitStatusError(
                state, status, f"failed creating commit status for '{org_id}/{repo_name}/{sha}'\n{status}: {body}"
            )

        _logger.debug("created commit status for sha '%s' in repo '%s/%s'", sha, org_id, repo_name)
