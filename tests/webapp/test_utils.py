#  *******************************************************************************
#  Copyright (c) 2024 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import contextlib
import json
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from pretend import stub

from otterdog.webapp import utils
from otterdog.webapp.policies.macos_large_runners import MacOSLargeRunnersUsagePolicy
from otterdog.webapp.utils import (
    backoff_if_needed,
    contains_team_matching_approval_pattern,
    current_utc_time,
    describe_approval_teams,
    get_approval_team_patterns,
    team_matches_approval_pattern,
)


async def test_backoff_if_needed():
    # check that we wait the required timeout period
    start = current_utc_time()
    await backoff_if_needed(start, timedelta(seconds=3))
    end = current_utc_time()
    assert end - start > timedelta(seconds=3)

    # check that we do not wait if the required timeout already expired
    start = current_utc_time()
    await backoff_if_needed(start - timedelta(seconds=60), timedelta(seconds=3))
    end = current_utc_time()
    assert end - start < timedelta(seconds=1)


async def test_get_approval_team_patterns_splits_and_strips_entries(app):
    async with app.app_context():
        app.config["GITHUB_APPROVAL_TEAMS"] = " project-leads , .*-committers$ "
        assert await get_approval_team_patterns() == ["project-leads", ".*-committers$"]

        app.config["GITHUB_APPROVAL_TEAMS"] = "project-leads$"
        assert await get_approval_team_patterns() == ["project-leads$"]


def _installation_with_approval_teams(approval_teams: str | None):
    installation = AsyncMock()
    installation.approval_teams = approval_teams
    return installation


async def test_get_approval_team_patterns_org_override(app):
    async with app.app_context():
        app.config["GITHUB_APPROVAL_TEAMS"] = "project-leads$"

        with patch(
            "otterdog.webapp.db.service.get_installation_by_github_id",
            return_value=_installation_with_approval_teams("org-leads,.*-maintainers$"),
        ):
            assert await get_approval_team_patterns("SomeOrg") == ["org-leads", ".*-maintainers$"]

        # no installation found for the org: falls back to the global setting
        with patch("otterdog.webapp.db.service.get_installation_by_github_id", return_value=None):
            assert await get_approval_team_patterns("SomeOrg") == ["project-leads$"]

        # installation found but without an override: falls back to the global setting
        with patch(
            "otterdog.webapp.db.service.get_installation_by_github_id",
            return_value=_installation_with_approval_teams(None),
        ):
            assert await get_approval_team_patterns("SomeOrg") == ["project-leads$"]


async def test_team_matches_approval_pattern_with_literal_and_regex_entries(app):
    async with app.app_context():
        app.config["GITHUB_APPROVAL_TEAMS"] = "project-leads,.*-committers$"

        assert await team_matches_approval_pattern("org/project-leads") is True
        assert await team_matches_approval_pattern("org/example-committers") is True
        assert await team_matches_approval_pattern("org/some-other-team") is False

        # Invalid regex entries should be ignored (and must not crash matching)
        app.config["GITHUB_APPROVAL_TEAMS"] = "(,project-leads$"
        assert await team_matches_approval_pattern("org/project-leads") is True


async def test_contains_team_matching_approval_pattern(app):
    async with app.app_context():
        app.config["GITHUB_APPROVAL_TEAMS"] = "project-leads$"

        assert await contains_team_matching_approval_pattern(["org/some-team", "org/project-leads"]) is True
        assert await contains_team_matching_approval_pattern(["org/some-team", "org/other-team"]) is False
        assert await contains_team_matching_approval_pattern([]) is False


async def test_describe_approval_teams(app):
    async with app.app_context():
        app.config["GITHUB_APPROVAL_TEAMS"] = "project-leads$"

        assert await describe_approval_teams(None) == "a team matching pattern 'project-leads$'"
        assert await describe_approval_teams(["org/project-leads"]) == "team 'org/project-leads'"
        assert await describe_approval_teams(["org/team-a", "org/team-b"]) == "team 'org/team-a' or 'org/team-b'"
        assert await describe_approval_teams([]) == (
            "a team matching pattern 'project-leads$' "
            "(no team in this organization currently matches any of these patterns)"
        )


async def test_describe_approval_teams_with_multiple_patterns(app):
    async with app.app_context():
        app.config["GITHUB_APPROVAL_TEAMS"] = "project-leads$,.*-committers$"

        assert await describe_approval_teams(None) == "a team matching patterns 'project-leads$' or '.*-committers$'"


@pytest.mark.parametrize(
    "default_branch, branch_in_url", [("main", "main"), ("develop", "develop"), ("release#1", "release%231")]
)
async def test_global_policies_skip_a_retired_policy_type(app, monkeypatch, caplog, default_branch, branch_in_url):
    files = {
        # the retired policy comes first, the policy after it is lost if it stops the loading
        "policies/dependency_track_upload.yml": (
            "name: Upload sbom data to https://sbom.eclipse.org\n"
            "type: dependency_track_upload\n"
            "config:\n"
            '  artifact_name: "eclipse-sbom-data"\n'
            '  workflow_filter: "eclipse-csi/workflows/.github/workflows/store-sbom-data.yml.*"\n'
        ),
        "policies/macos_large_runners.yml": "type: macos_large_runners\nconfig:\n  allowed: false\n",
    }

    async def get_content_object(owner, repo, path, ref=None):
        assert (owner, repo, path) == ("dummy-owner", "dummy-repo", "policies")
        return [{"path": path} for path in files]

    async def get_content(owner, repo, path, ref=None):
        return files[path]

    async def get_default_branch(owner, repo):
        return default_branch

    @contextlib.asynccontextmanager
    async def rest_api(auth_strategy, cache_strategy):
        yield stub(
            content=stub(get_content_object=get_content_object, get_content=get_content),
            repo=stub(get_default_branch=get_default_branch),
        )

    monkeypatch.setattr(utils, "RestApi", rest_api)
    monkeypatch.setattr(utils, "get_github_cache", lambda: None)

    async with app.app_context():
        with caplog.at_level(logging.ERROR):
            policies = await utils._load_global_policies()

    (policy,) = policies
    assert isinstance(policy, MacOSLargeRunnersUsagePolicy)
    assert policy.allowed is False
    # the link names the default branch of the repository, not `main`, encoded for a URL
    assert (
        policy.path
        == f"https://github.com/dummy-owner/dummy-repo/blob/{branch_in_url}/policies/macos_large_runners.yml"
    )

    (record,) = caplog.records
    assert record.name == "otterdog.webapp.utils"
    assert record.getMessage() == "failed reading global policy from path 'policies/dependency_track_upload.yml'"
    assert isinstance(record.exc_info[1], ValueError)


@pytest.mark.parametrize(
    "default_branch, branch_in_url", [("main", "main"), ("develop", "develop"), ("release#1", "release%231")]
)
async def test_global_blueprints_link_to_the_default_branch_of_the_repository(
    app, monkeypatch, default_branch, branch_in_url
):
    """
    Given a global blueprint in a configuration repository with the default branch `main` or another one
    When the global blueprints are loaded at the commit of a push
    Then the blueprint links to its file on the default branch, not at that commit: the link is also the
    `blueprint_url` that blueprints render, which stays the same from one push to the next, and for `main` as before
    """
    blueprint = "id: readme\ntype: required_file\nconfig:\n  files:\n    - path: README.md\n      content: x\n"

    async def get_content_object(owner, repo, path, ref=None):
        assert (owner, repo, path, ref) == ("dummy-owner", "dummy-repo", "blueprints", "abc123")
        return [{"path": "blueprints/readme.yml"}]

    async def get_content(owner, repo, path, ref=None):
        return blueprint

    async def get_default_branch(owner, repo):
        return default_branch

    @contextlib.asynccontextmanager
    async def rest_api(auth_strategy, cache_strategy):
        yield stub(
            content=stub(get_content_object=get_content_object, get_content=get_content),
            repo=stub(get_default_branch=get_default_branch),
        )

    monkeypatch.setattr(utils, "RestApi", rest_api)
    monkeypatch.setattr(utils, "get_github_cache", lambda: None)

    async with app.app_context():
        (loaded,) = await utils._load_global_blueprints("abc123")

    assert loaded.path == f"https://github.com/dummy-owner/dummy-repo/blob/{branch_in_url}/blueprints/readme.yml"


class _RedisHashes:
    """The hashes of redis, and the script that caches the configuration."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}

    async def hset(self, key, mapping):
        self.hashes.setdefault(key, {}).update(mapping)

    async def hgetall(self, key):
        return {field.encode(): value.encode() for field, value in self.hashes.get(key, {}).items()}

    async def eval(self, script, numkeys, key, *args):
        assert script == utils._CACHE_CONFIG_UNLESS_NEWER
        configuration, created_at = args
        cached = self.hashes.get(key, {})
        if "configuration" in cached and cached.get("created_at", "") > created_at:
            return [cached["configuration"].encode(), cached["created_at"].encode()]
        self.hashes[key] = {"configuration": configuration, "created_at": created_at}
        return None


async def test_a_configuration_sent_again_does_not_replace_a_more_recent_one(app, monkeypatch, tmp_path):
    """
    The client sends the command caching a configuration again when its reply was lost, by then another worker may
    have cached the configuration of a later push: the workers would load the outdated one.
    """
    redis = _RedisHashes()
    now = datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC)
    times = iter([now, now + timedelta(seconds=2), now + timedelta(seconds=1)])

    async def load(sha):
        return stub(configuration={"sha": sha})

    monkeypatch.setattr(utils, "get_redis", lambda: redis)
    monkeypatch.setattr(utils, "_get_otterdog_config_url", lambda: "url")
    monkeypatch.setattr(utils, "_load_otterdog_config", load)
    monkeypatch.setattr(utils, "current_utc_time", lambda: next(times))
    monkeypatch.setattr(utils, "_OTTERDOG_CONFIG", None)
    monkeypatch.setattr(utils, "_OTTERDOG_CONFIG_RETRIEVED_AT", None)
    app.config["APP_ROOT"] = str(tmp_path)

    async with app.app_context():
        await utils.refresh_otterdog_config("first")
        await utils.refresh_otterdog_config("third")
        # cached before the third, its command reaches redis again after it
        await utils.refresh_otterdog_config("second")

    assert redis.hashes["config:url"] == {
        "configuration": '{"sha": "third"}',
        "created_at": (now + timedelta(seconds=2)).isoformat(),
    }


async def test_a_refresh_goes_on_with_the_more_recent_configuration_cached_meanwhile(app, monkeypatch, tmp_path):
    """
    The reply to the command caching the configuration of a push is lost, and the worker handling a later push
    caches its own, and updates the installations from it, before the client sends the command again: updating
    them from the configuration of the first push would then revert them.
    """
    redis = _RedisHashes()
    now = datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC)
    defaults = {"jsonnet": {"base_template": "https://github.com/org/repo#template.libsonnet@main"}}
    earlier = {"defaults": defaults, "organizations": [{"name": "project", "github_id": "org"}]}
    later = {"defaults": defaults, "organizations": [{"name": "project", "github_id": "org", "admin_teams": "team"}]}

    async def load(sha):
        return stub(configuration=earlier)

    execute = redis.eval

    async def execute_again_after_a_later_push(script, numkeys, key, *args):
        await execute(script, numkeys, key, *args)
        redis.hashes[key] = {"configuration": json.dumps(later), "created_at": (now + timedelta(seconds=1)).isoformat()}
        return await execute(script, numkeys, key, *args)

    monkeypatch.setattr(redis, "eval", execute_again_after_a_later_push)
    monkeypatch.setattr(utils, "get_redis", lambda: redis)
    monkeypatch.setattr(utils, "_get_otterdog_config_url", lambda: "url")
    monkeypatch.setattr(utils, "_load_otterdog_config", load)
    monkeypatch.setattr(utils, "current_utc_time", lambda: now)
    monkeypatch.setattr(utils, "_OTTERDOG_CONFIG", None)
    monkeypatch.setattr(utils, "_OTTERDOG_CONFIG_RETRIEVED_AT", None)
    app.config["APP_ROOT"] = str(tmp_path)

    async with app.app_context():
        config = await utils.refresh_otterdog_config("earlier-sha")

        assert config.configuration == later
        assert config.get_organization_config("project").admin_teams == "team"
        # the worker keeps it as well, and does not load it again
        assert await utils.get_otterdog_config() is config

    assert json.loads(redis.hashes["config:url"]["configuration"]) == later
