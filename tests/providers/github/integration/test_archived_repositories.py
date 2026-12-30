#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""
Changes of archived repositories, from the diff to the requests sent to GitHub.

GitHub makes an archived repository read-only, but still accepts some of the changes otterdog makes. Each test names,
under "Observed", what GitHub answered to these requests on a test organization (Enterprise Cloud, 2026-12-19), where
every request otterdog can send for a repository was sent once while the repository was not archived and once while it
was.

The HTTP mock fails on any request that a test does not expect, and on any expected request that is not sent. A test
that expects no request therefore checks that nothing is sent.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from otterdog.models.branch_protection_rule import BranchProtectionRule
from otterdog.models.environment import Environment
from otterdog.models.repo_actions_policy import RepositoryActionsPolicy
from otterdog.models.repo_ruleset import RepositoryRuleset
from otterdog.models.repo_variable import RepositoryVariable
from otterdog.models.repo_webhook import RepositoryWebhook
from otterdog.models.repository import Repository
from otterdog.providers.github.rest import repo_client
from otterdog.utils import jsonnet_evaluate_snippet

from .helpers.model import ModelForContext

if TYPE_CHECKING:
    from otterdog.models import LivePatch, ModelObject

    from .conftest import GitHubProviderTestKit

ORG_ID = "test-org"
REPO_NAME = "test-repo"
REPO_URL = f"/repos/{ORG_ID}/{REPO_NAME}"

_DEFAULTS = "./otterdog/resources/defaults/otterdog-defaults.libsonnet"


def defaults_data(function: str, **overrides: Any) -> dict[str, Any]:
    """Returns the configuration data of a function of the default template, e.g. `newRepoWebhook('<url>')`."""
    data = jsonnet_evaluate_snippet(f"(import '{_DEFAULTS}').{function}")
    data.update(overrides)
    return data


def from_defaults(model: type[ModelObject], function: str, **overrides: Any) -> Any:
    """Returns a model object created by a function of the default template, e.g. `newRepoWebhook('<url>')`."""
    return model.from_model_data(defaults_data(function, **overrides))


def repository(archived: bool, name: str = REPO_NAME, **settings: Any) -> Repository:
    """Returns a repository with the given settings; the settings that are not given are not compared."""
    return Repository.from_model_data({"name": name, "archived": archived, **settings})


async def apply(github: GitHubProviderTestKit, current: Repository | None, expected: Repository, **context: Any):
    """
    Computes the changes from the current to the expected repository and applies them, the patches that make a
    repository read-only last, as `apply` does. Like `apply`, a failed patch does not stop the others; the failures are
    raised together at the end.
    """
    live_patch_context = dataclasses.replace(ModelForContext(ORG_ID).live_patch_context, **context)
    patches: list[LivePatch] = []
    Repository.generate_live_patch(expected, current, None, live_patch_context, patches.append)

    failures: list[RuntimeError] = []
    for patch in sorted(patches, key=lambda patch: patch.changes_object_to_readonly):
        try:
            await patch.apply(ORG_ID, github.provider)
        except RuntimeError as ex:
            failures.append(ex)

    if failures:
        raise ExceptionGroup("failed to apply patches", failures)


@pytest.mark.parametrize(
    "setting, current_value, expected_value",
    [
        ("description", "old", "new"),
        ("has_discussions", False, True),
        ("allow_forking", True, False),
        ("default_branch", "main", "develop"),
        ("private", False, True),
    ],
)
async def test_settings_rejected_on_an_archived_repository_are_not_sent(
    github: GitHubProviderTestKit, setting, current_value, expected_value
):
    """
    Given an archived repository that stays archived, and a setting that differs from the configuration, e.g. after a
    changed default of the template,
    when apply runs,
    then no request is sent, and apply does not fail.

    Observed: GitHub answers `PATCH /repos/{org}/{repo}` with any of these settings on an archived repository with
    403 'Repository was archived so is read-only.'.
    """
    current = repository(archived=True, **{setting: current_value})
    expected = repository(archived=True, **{setting: expected_value})

    await apply(github, current, expected)


async def test_archived_repository_whose_configuration_does_not_set_archived_stays_archived(
    github: GitHubProviderTestKit,
):
    """
    Given an archived repository whose configuration does not set `archived`, with another description and a changed
    ruleset,
    when apply runs,
    then no request is sent: an unset value is not compared, so the repository stays archived.

    Observed on an archived repository: GitHub rejects `PATCH /repos/{org}/{repo}` with `description`, and updating a
    ruleset, `PUT /repos/{org}/{repo}/rulesets/{id}`, both with 403 'Repository was archived so is read-only.'.
    """
    current = repository(archived=True, description="old")
    current.rulesets = [from_defaults(RepositoryRuleset, "newRepoRuleset('main')")]
    expected = Repository.from_model_data({"name": REPO_NAME, "description": "new"})
    expected.rulesets = [from_defaults(RepositoryRuleset, "newRepoRuleset('main')", enforcement="disabled")]

    await apply(github, current, expected)


async def test_topics_of_an_archived_repository_are_updated(github: GitHubProviderTestKit):
    """
    Given an archived repository that stays archived, with other topics in the configuration,
    when apply runs,
    then the topics are replaced with `PUT /repos/{org}/{repo}/topics`.

    Observed: GitHub accepts this request on an archived repository (200).
    """
    github.http.expect("PUT", f"{REPO_URL}/topics", request_json={"names": ["new"]}, response_json={"names": ["new"]})

    await apply(github, repository(archived=True, topics=["old"]), repository(archived=True, topics=["new"]))


async def test_custom_properties_of_an_archived_repository_are_updated(github: GitHubProviderTestKit):
    """
    Given an archived repository that stays archived, with another value of a custom property in the configuration,
    when apply runs,
    then the value is set with `PATCH /repos/{org}/{repo}/properties/values`.

    Observed: GitHub accepts this request on an archived repository (204).
    """
    github.http.expect(
        "PATCH",
        f"{REPO_URL}/properties/values",
        request_json={"properties": [{"property_name": "team", "value": "b"}]},
        response_status=204,
    )

    await apply(
        github,
        repository(archived=True, custom_properties={"team": "a"}),
        repository(archived=True, custom_properties={"team": "b"}),
    )


async def test_team_permissions_of_an_archived_repository_are_updated(github: GitHubProviderTestKit):
    """
    Given an archived repository that stays archived, with another permission of a team in the configuration,
    when apply runs,
    then the permission is set with `PUT /orgs/{org}/teams/{team}/repos/{org}/{repo}`.

    Observed: GitHub accepts adding and changing the permission of a team on an archived repository with this request,
    and removing it with `DELETE` (204 each).
    """
    github.http.expect(
        "PUT",
        f"/orgs/{ORG_ID}/teams/committers/repos/{ORG_ID}/{REPO_NAME}",
        request_json={"permission": "maintain"},
        response_status=204,
    )

    await apply(
        github,
        repository(archived=True, team_permissions={"committers": "push"}),
        repository(archived=True, team_permissions={"committers": "maintain"}),
    )


async def test_webhooks_of_an_archived_repository_are_updated_and_deleted_but_not_created(
    github: GitHubProviderTestKit,
):
    """
    Given an archived repository that stays archived, with one webhook changed, one removed and one added in the
    configuration,
    when apply runs with `--delete-resources`,
    then the changed webhook is updated and the removed one deleted, but the added one is not created.

    Observed on an archived repository: GitHub accepts updating a webhook, `PATCH /repos/{org}/{repo}/hooks/{id}`
    (200), and deleting one, `DELETE` (204), but rejects creating one, `POST /repos/{org}/{repo}/hooks`, with 403
    'Repository was archived so is read-only.'.
    """
    # the live webhooks have the ids GitHub gave them, the configured ones have none
    changed = from_defaults(RepositoryWebhook, "newRepoWebhook('https://example.com/changed')", id=1)
    removed = from_defaults(RepositoryWebhook, "newRepoWebhook('https://example.com/removed')", id=2)
    added = from_defaults(RepositoryWebhook, "newRepoWebhook('https://example.com/added')")
    current = repository(archived=True)
    current.webhooks = [changed, removed]
    expected = repository(archived=True)
    expected.webhooks = [dataclasses.replace(changed, id=None, events=["issues"]), added]

    github.http.expect(
        "PATCH",
        f"{REPO_URL}/hooks/1",
        request_json={
            "active": True,
            "events": ["issues"],
            "config": {
                "url": "https://example.com/changed",
                "content_type": "form",
                "insecure_ssl": "0",
                "secret": None,
            },
        },
        response_json={"id": 1},
    )
    github.http.expect("DELETE", f"{REPO_URL}/hooks/2", response_status=204)

    await apply(github, current, expected, delete_resources=True)


async def test_variables_and_environments_of_an_archived_repository_are_created(github: GitHubProviderTestKit):
    """
    Given an archived repository that stays archived, with a new variable and a new environment in the configuration,
    when apply runs,
    then the variable and the environment are created.

    Observed on an archived repository: GitHub accepts creating a variable, `POST /repos/{org}/{repo}/actions/variables`
    (201), and an environment, `PUT /repos/{org}/{repo}/environments/{name}` (200). It accepted updating and deleting
    them as well, and the same requests for secrets.
    """
    expected = repository(archived=True)
    expected.variables = [from_defaults(RepositoryVariable, "newRepoVariable('NEW')", value="value")]
    expected.environments = [from_defaults(Environment, "newEnvironment('production')")]

    github.http.expect(
        "POST", f"{REPO_URL}/actions/variables", request_json={"name": "NEW", "value": "value"}, response_status=201
    )
    github.http.expect(
        "PUT",
        f"{REPO_URL}/environments/production",
        request_json={"wait_timer": 0, "reviewers": [], "prevent_self_review": False, "deployment_branch_policy": None},
        response_json={"name": "production"},
    )
    # otterdog reads the deployment branch policies of the new environment to align them with the configured ones
    github.http.expect(
        "GET", f"{REPO_URL}/environments/production/deployment-branch-policies", response_json={"branch_policies": []}
    )

    await apply(github, repository(archived=True), expected)


@pytest.mark.parametrize(
    "field, current_object, changed_object, added_object",
    [
        pytest.param(
            "branch_protection_rules",
            from_defaults(BranchProtectionRule, "newBranchProtectionRule('main')"),
            from_defaults(BranchProtectionRule, "newBranchProtectionRule('main')", requires_linear_history=True),
            from_defaults(BranchProtectionRule, "newBranchProtectionRule('release/*')"),
            id="branch protection rules",
        ),
        pytest.param(
            "rulesets",
            from_defaults(RepositoryRuleset, "newRepoRuleset('main')"),
            from_defaults(RepositoryRuleset, "newRepoRuleset('main')", enforcement="disabled"),
            from_defaults(RepositoryRuleset, "newRepoRuleset('release')"),
            id="rulesets",
        ),
        pytest.param(
            "actions_policies",
            from_defaults(RepositoryActionsPolicy, "newRepoActionsPolicy('pinned')", allowed_events=["push"]),
            from_defaults(RepositoryActionsPolicy, "newRepoActionsPolicy('pinned')", allowed_events=["pull_request"]),
            from_defaults(RepositoryActionsPolicy, "newRepoActionsPolicy('locked')", allowed_events=["push"]),
            id="actions policies",
        ),
    ],
)
async def test_changes_of_protection_rules_of_an_archived_repository_are_not_sent(
    github: GitHubProviderTestKit, field, current_object, changed_object, added_object
):
    """
    Given an archived repository that stays archived, with one protection rule changed, one removed and one added in
    the configuration,
    when apply runs with `--delete-resources`,
    then no request is sent.

    Observed on an archived repository: GitHub rejects creating, updating and deleting a branch protection rule
    (GraphQL error 'Repository is archived'), a ruleset (`/repos/{org}/{repo}/rulesets`) and an actions policy
    (`/repos/{org}/{repo}/actions/policies`), the last two with 403 'Repository was archived so is read-only.'.
    """
    # a live rule that the configuration no longer has: a copy of the added one under another key
    removed_object = dataclasses.replace(added_object, **{added_object.get_key(): "removed"})
    current = repository(archived=True)
    setattr(current, field, [current_object, removed_object])
    expected = repository(archived=True)
    setattr(expected, field, [changed_object, added_object])

    await apply(github, current, expected, delete_resources=True)


async def test_rename_of_an_archived_repository_fails_and_its_other_changes_use_its_current_name(
    github: GitHubProviderTestKit,
):
    """
    Given an archived repository that stays archived, under a new name in the configuration, with its old name as alias,
    a new variable and a new variable of an existing environment,
    when apply runs,
    then the rename is sent and its rejection makes apply fail, and both variables are created under the current name.

    The rename is not ignored like the other rejected settings: the webapp would otherwise take the new name as
    applied, as it compares the configuration with the previous one, and send later changes to that name.

    Observed on an archived repository: GitHub rejects renaming it, `PATCH /repos/{org}/{repo}` with `name`, with 403
    'Repository was archived so is read-only.', and accepts creating a variable of the repository (201) or of an
    environment (201).
    """
    current = repository(archived=True, name="old-name", environments=[defaults_data("newEnvironment('production')")])
    expected = repository(
        archived=True,
        name="new-name",
        aliases=["old-name"],
        environments=[
            defaults_data(
                "newEnvironment('production')", variables=[defaults_data("newEnvVariable('NEW')", value="value")]
            )
        ],
    )
    expected.variables = [from_defaults(RepositoryVariable, "newRepoVariable('NEW')", value="value")]

    github.http.expect(
        "PATCH",
        f"/repos/{ORG_ID}/old-name",
        request_json={"name": "new-name"},
        response_status=403,
        response_json={"message": "Repository was archived so is read-only."},
    )
    github.http.expect(
        "POST",
        f"/repos/{ORG_ID}/old-name/actions/variables",
        request_json={"name": "NEW", "value": "value"},
        response_status=201,
    )
    github.http.expect(
        "POST",
        f"/repos/{ORG_ID}/old-name/environments/production/variables",
        request_json={"name": "NEW", "value": "value"},
        response_status=201,
    )

    with pytest.raises(ExceptionGroup) as failures:
        await apply(github, current, expected)

    assert failures.group_contains(RuntimeError, match="failed to update settings for repo 'old-name'")
    assert len(failures.value.exceptions) == 1


async def test_renamed_repository_that_is_not_archived_gets_its_changes_under_its_new_name(
    github: GitHubProviderTestKit,
):
    """
    Given a repository that is not archived, under a new name in the configuration, with its old name as alias, and a
    new variable,
    when apply runs,
    then the repository is renamed, and the variable is created under its new name.

    Observed: GitHub renames a repository that is not archived with `PATCH /repos/{org}/{repo}` and `name` (200).
    """
    current = repository(archived=False, name="old-name")
    expected = repository(archived=False, name="new-name", aliases=["old-name"])
    expected.variables = [from_defaults(RepositoryVariable, "newRepoVariable('NEW')", value="value")]

    github.http.expect(
        "PATCH", f"/repos/{ORG_ID}/old-name", request_json={"name": "new-name"}, response_json={"name": "new-name"}
    )
    github.http.expect(
        "POST",
        f"/repos/{ORG_ID}/new-name/actions/variables",
        request_json={"name": "NEW", "value": "value"},
        response_status=201,
    )

    await apply(github, current, expected)


@pytest.mark.parametrize(
    "archived_before, archived_after", [(False, True), (True, False)], ids=["archive", "unarchive"]
)
async def test_settings_of_a_repository_archived_or_unarchived_by_the_same_apply_are_sent(
    github: GitHubProviderTestKit, archived_before, archived_after
):
    """
    Given a repository that the configuration archives or unarchives, with another description,
    when apply runs,
    then `archived` and the description are sent together in one `PATCH /repos/{org}/{repo}`.

    Observed: GitHub accepts `archived: true` and `archived: false` together with other settings in this request (200),
    and applies both.
    """
    github.http.expect(
        "PATCH",
        REPO_URL,
        request_json={"archived": archived_after, "description": "new"},
        response_json={"name": REPO_NAME},
    )

    await apply(
        github,
        repository(archived=archived_before, description="old"),
        repository(archived=archived_after, description="new"),
    )


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch):
    """Skips the wait after creating a repository."""
    monkeypatch.setattr(repo_client.asyncio, "sleep", AsyncMock())


async def test_new_archived_repository_gets_its_webhooks(github: GitHubProviderTestKit, no_sleep):
    """
    Given a new repository that is archived in the configuration and has a webhook,
    when apply runs,
    then the repository is created and its webhook too. The repository is not archived by this apply: the next apply
    archives it.

    Observed: GitHub creates a repository unarchived even with `"archived": true` in `POST /orgs/{org}/repos` (201), so
    its webhooks can still be created.
    """
    expected = repository(archived=True)
    expected.webhooks = [from_defaults(RepositoryWebhook, "newRepoWebhook('https://example.com/added')")]

    github.http.expect(
        "POST",
        f"/orgs/{ORG_ID}/repos",
        request_json={"name": REPO_NAME, "archived": True, "auto_init": False},
        response_json={"name": REPO_NAME, "archived": False},
    )
    github.http.expect(
        "POST",
        f"{REPO_URL}/hooks",
        request_json={
            "name": "web",
            "active": True,
            "events": [],
            "config": {"url": "https://example.com/added", "content_type": "form", "insecure_ssl": "0", "secret": None},
        },
        response_json={"id": 1},
    )

    await apply(github, None, expected)


@pytest.mark.parametrize(
    "creation, expected_requests",
    [
        pytest.param(
            {"template_repository": "template-org/template"},
            [
                (
                    "POST",
                    "/repos/template-org/template/generate",
                    {"owner": ORG_ID, "name": REPO_NAME, "include_all_branches": False, "private": False},
                )
            ],
            id="from a template",
        ),
        pytest.param(
            {"forked_repository": "upstream-org/upstream", "fork_default_branch_only": True},
            [
                (
                    "POST",
                    "/repos/upstream-org/upstream/forks",
                    {"organization": ORG_ID, "name": REPO_NAME, "default_branch_only": True},
                )
            ],
            id="as a fork",
        ),
    ],
)
async def test_new_archived_repository_created_from_a_template_or_as_a_fork_gets_no_protection_rules(
    github: GitHubProviderTestKit, monkeypatch: pytest.MonkeyPatch, creation, expected_requests
):
    """
    Given a new repository that is archived in the configuration, created from a template or as a fork, with a
    ruleset,
    when apply runs,
    then the repository is created and archived right after, as otterdog applies its settings in the same step, and
    the ruleset is not created.

    Observed: GitHub archives a repository with `PATCH /repos/{org}/{repo}` and `{"archived": true}` (200), and then
    rejects creating a ruleset, `POST /repos/{org}/{repo}/rulesets`, with 403 'Repository was archived so is
    read-only.'.
    """
    expected = repository(archived=True, **creation)
    expected.rulesets = [from_defaults(RepositoryRuleset, "newRepoRuleset('main')")]

    for method, url, request_json in expected_requests:
        github.http.expect(method, url, request_json=request_json, response_json={"name": REPO_NAME})

    # the settings of the created repository, which otterdog reads to send only the ones that differ
    monkeypatch.setattr(
        github.provider.rest_api.repo, "get_repo_data", AsyncMock(return_value={"name": REPO_NAME, "archived": False})
    )
    github.http.expect("PATCH", REPO_URL, request_json={"archived": True}, response_json={"name": REPO_NAME})

    await apply(github, None, expected)
