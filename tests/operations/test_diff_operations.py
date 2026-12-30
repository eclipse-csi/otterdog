#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import json
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pretend
import pytest

from otterdog.config import OrganizationConfig
from otterdog.credentials import CredentialPlaceHolders
from otterdog.credentials.secret_access_policy import SecretAccessMode, SecretAccessPolicy
from otterdog.jsonnet import JsonnetConfig
from otterdog.models import LivePatchContext, LivePatchType, ResourceSelector
from otterdog.models.github_organization import GitHubOrganization
from otterdog.models.team import Team
from otterdog.operations.apply import ApplyOperation
from otterdog.operations.check_status import CheckStatusOperation
from otterdog.operations.local_apply import LocalApplyOperation
from otterdog.operations.local_plan import LocalPlanOperation
from otterdog.operations.plan import PlanOperation
from otterdog.operations.validate import ValidationStatus
from otterdog.utils import ExclusionPatterns, IndentingPrinter, LogLevel, unwrap

_BASE_TEMPLATE = "https://github.com/otterdog/test-defaults#test-defaults.libsonnet@main"


def _create_org_config(tmp_path: Path, with_config_files: bool, base_differs: bool = True) -> OrganizationConfig:
    """Create a local-only organization config and, when requested, its desired and BASE files.

    The desired file describes the configuration being planned. The BASE file represents the live
    configuration and can differ in one repository description, giving the operation an observable
    change to report without contacting GitHub.
    """
    jsonnet_config = JsonnetConfig("test-org", str(tmp_path), _BASE_TEMPLATE, local_only=True)
    Path(jsonnet_config.template_file).parent.mkdir(parents=True)
    Path(jsonnet_config.template_file).write_text("{}", encoding="utf-8")

    if with_config_files:
        resource_file = Path(__file__).parents[1] / "models" / "resources" / "otterdogtest.json"
        expected_data = json.loads(resource_file.read_text(encoding="utf-8"))
        expected_data["project_name"] = "test-project"
        expected_data["github_id"] = "test-org"

        current_data = deepcopy(expected_data)
        if base_differs:
            current_data["repositories"][0]["description"] = "changed in GitHub"

        config_file = Path(jsonnet_config.org_config_file)
        config_file.parent.mkdir(parents=True, exist_ok=True)
        config_file.write_text(json.dumps(expected_data), encoding="utf-8")
        Path(f"{config_file}-BASE").write_text(json.dumps(current_data), encoding="utf-8")

    return OrganizationConfig(
        "test-project",
        "test-org",
        ".config",
        _BASE_TEMPLATE,
        jsonnet_config,
        {},
    )


def _initialize_operation(
    operation,
    monkeypatch,
    output: StringIO,
    client,
    current_org=None,
    exclude_teams_pattern=None,
    secret_access_policy=None,
    validation_status: ValidationStatus | None = None,
    mock_validation: bool = True,
):
    """
    Initialize an operation while replacing only GitHub and validation boundaries.
    """
    monkeypatch.setattr(operation, "setup_github_client", lambda org_config: client)
    if mock_validation:
        monkeypatch.setattr(operation, "validate", AsyncMock(return_value=validation_status or ValidationStatus()))
    if current_org is not None:
        monkeypatch.setattr(operation, "load_current_org", AsyncMock(return_value=current_org))

    config = pretend.stub(
        exclude_teams_pattern=exclude_teams_pattern,
        configuration={},
        get_secret_access_policy=lambda org_config: secret_access_policy,
    )
    operation.init(config, IndentingPrinter(output, log_level=LogLevel.ERROR))


async def test_local_plan_reports_changes_for_a_configuration_difference(tmp_path, monkeypatch):
    """
    A local plan reports the difference between the desired and BASE configurations.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True)
    output = StringIO()
    operation = LocalPlanOperation("-BASE", "*", False, False, False, "")
    client = pretend.stub(close=AsyncMock())
    _initialize_operation(operation, monkeypatch, output, client)

    result = await operation.execute(org_config)

    assert result == 0
    assert "1 to change" in output.getvalue()


async def test_local_plan_returns_failure_when_the_configuration_is_missing(tmp_path, monkeypatch):
    """
    A local plan returns failure and explains when the desired configuration is absent.
    """
    org_config = _create_org_config(tmp_path, with_config_files=False)
    output = StringIO()
    operation = LocalPlanOperation("-BASE", "*", False, False, False, "")
    client = pretend.stub(close=AsyncMock())
    _initialize_operation(operation, monkeypatch, output, client)

    result = await operation.execute(org_config)

    assert result == 1
    assert "does not yet exist" in output.getvalue()


_TEMPLATE_WITH_DEFAULT_TEAM = """
{
  newOrg(project_name, org_id):: {
    project_name: project_name,
    github_id: org_id,
    settings: {},
    teams: [{ name: "default-project-leads", privacy: "visible" }],
  },
}
"""


_GITHUB_TEAMS = [
    {"name": "default-project-leads", "slug": "default-project-leads"},
    {"name": "my-project-leads", "slug": "my-project-leads"},
    {"name": "Other Project Leads", "slug": "other-project-leads"},
    {"name": "my-team", "slug": "my-team"},
    {"name": "other-team", "slug": "other-team"},
]

_LOCAL_OPERATIONS = pytest.mark.parametrize(
    "create_operation",
    [
        pytest.param(lambda: LocalPlanOperation("-BASE", "*", False, False, False, "", True), id="local-plan"),
        pytest.param(
            lambda: LocalApplyOperation("-BASE", True, True, "*", False, False, False, "", True), id="local-apply"
        ),
    ],
)


async def _diff_teams(tmp_path, monkeypatch, operation, base_teams, expected_teams):
    """
    Runs a local operation between a BASE and a desired configuration that differ in their teams only,
    with the teams matching '.*-project-leads' managed outside otterdog.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True, base_differs=False)
    jsonnet_config = org_config.jsonnet_config
    Path(jsonnet_config.template_file).write_text(_TEMPLATE_WITH_DEFAULT_TEAM, encoding="utf-8")
    for file_name, team_names in (
        (jsonnet_config.org_config_file, expected_teams),
        (f"{jsonnet_config.org_config_file}-BASE", base_teams),
    ):
        config_file = Path(file_name)
        config_data = json.loads(config_file.read_text(encoding="utf-8"))
        config_data["teams"] = [{"name": name, "privacy": "visible"} for name in team_names]
        config_file.write_text(json.dumps(config_data), encoding="utf-8")

    client = pretend.stub(
        close=AsyncMock(),
        get_org_teams=AsyncMock(return_value=_GITHUB_TEAMS),
        add_org_team=AsyncMock(),
        delete_org_team=AsyncMock(),
    )
    results = []
    operation.set_callback(results.append)
    _initialize_operation(
        operation, monkeypatch, StringIO(), client, exclude_teams_pattern=ExclusionPatterns([".*-project-leads"])
    )

    assert await operation.execute(org_config) == 0
    patches = [
        (patch.patch_type, unwrap(patch.expected_object or patch.current_object).name) for patch in results[0].patches
    ]
    return patches, client


@_LOCAL_OPERATIONS
async def test_local_operations_do_not_remove_the_teams_managed_outside_otterdog(
    tmp_path, monkeypatch, create_operation
):
    """
    Like an organization loaded from GitHub, the BASE configuration of a local operation ignores the teams
    whose slug matches the exclusion patterns and that the default configuration does not declare, so removing
    them from the configuration does not delete them. The slug of a team is looked up on GitHub, as a
    configuration only holds its name.
    """
    base_teams = [
        "default-project-leads",
        "my-project-leads",
        # the slug, not the name, matches the exclusion pattern
        "Other Project Leads",
        # not on GitHub, its name is matched instead
        "new-project-leads",
        "my-team",
        "other-team",
    ]

    patches, client = await _diff_teams(
        tmp_path, monkeypatch, create_operation(), base_teams, ["default-project-leads", "my-team"]
    )

    assert patches == [(LivePatchType.REMOVE, "other-team")]
    client.get_org_teams.assert_awaited_once_with("test-org")


@_LOCAL_OPERATIONS
async def test_local_operations_keep_an_unchanged_team_managed_outside_otterdog(
    tmp_path, monkeypatch, create_operation
):
    """
    A team whose slug, but not its name, matches the exclusion patterns passes the validation. When the
    configuration keeps it unchanged, it is not ignored in BASE only, which would plan to add it again.
    """
    teams = ["default-project-leads", "Other Project Leads", "my-team"]

    patches, client = await _diff_teams(tmp_path, monkeypatch, create_operation(), teams, teams)

    assert patches == []
    client.get_org_teams.assert_not_awaited()
    client.add_org_team.assert_not_awaited()


async def test_remove_excluded_teams_does_not_look_up_the_known_slugs(tmp_path):
    """
    The teams loaded from GitHub already have a slug, which is matched without looking it up again.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True)
    jsonnet_config = org_config.jsonnet_config
    Path(jsonnet_config.template_file).write_text(_TEMPLATE_WITH_DEFAULT_TEAM, encoding="utf-8")
    org = GitHubOrganization.from_model_data(jsonnet_config.default_org_config_for_org_id("test-project", "test-org"))
    org.set_teams(
        [
            Team.from_provider_data("test-org", {"name": "Other Project Leads", "slug": "other-project-leads"}),
            Team.from_provider_data("test-org", {"name": "my-team", "slug": "my-team"}),
        ]
    )
    provider = pretend.stub(get_org_teams=AsyncMock())

    await org.remove_excluded_teams(
        "test-project", jsonnet_config, ExclusionPatterns([".*-project-leads"]), provider, None
    )

    assert [team.name for team in org.teams] == ["my-team"]
    provider.get_org_teams.assert_not_awaited()


async def test_apply_reports_no_changes_for_matching_configurations(tmp_path, monkeypatch):
    """
    Apply keeps its user-visible no-op behavior when the desired and live configurations match.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True, base_differs=False)
    expected_org = GitHubOrganization.load_from_file(org_config.github_id, org_config.jsonnet_config.org_config_file)
    output = StringIO()
    operation = ApplyOperation(True, True, "*", False, False, False, "", False)
    client = pretend.stub(close=AsyncMock())
    _initialize_operation(operation, monkeypatch, output, client, expected_org)

    result = await operation.execute(org_config)

    assert result == 0
    assert "No changes required." in output.getvalue()


async def test_apply_processes_a_non_empty_plan(tmp_path, monkeypatch):
    """
    Apply executes the generated patch and reports the completed plan.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True)
    current_org = GitHubOrganization.load_from_file(
        org_config.github_id, f"{org_config.jsonnet_config.org_config_file}-BASE"
    )
    output = StringIO()
    update_repo = AsyncMock()
    operation = ApplyOperation(True, True, "*", False, False, False, "", False)
    client = pretend.stub(
        close=AsyncMock(),
        update_repo=update_repo,
        get_skipped_repository_reason=lambda org_id, repo_name: None,
    )
    _initialize_operation(operation, monkeypatch, output, client, current_org)

    result = await operation.execute(org_config)

    assert result == 0
    assert "Executed plan" in output.getvalue()
    update_repo.assert_awaited_once()


def _org_config_referencing(tmp_path: Path, reference: str) -> tuple[OrganizationConfig, GitHubOrganization]:
    """
    Returns an organization config whose desired configuration adds a repository secret with the given reference to
    a credential provider, never an actual value, and the current organization.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True, base_differs=False)
    config_file = Path(org_config.jsonnet_config.org_config_file)
    current_org = GitHubOrganization.load_from_file(org_config.github_id, f"{config_file}-BASE")
    expected_data = json.loads(config_file.read_text(encoding="utf-8"))
    expected_data["repositories"][0]["secrets"] = [{"name": "TOKEN", "value": reference}]
    config_file.write_text(json.dumps(expected_data), encoding="utf-8")
    return org_config, current_org


def _pass_policy(org_config: OrganizationConfig) -> SecretAccessPolicy:
    return SecretAccessPolicy(
        SecretAccessMode.ENFORCE,
        {"pass": ["bots/{org_name}/**"]},
        CredentialPlaceHolders(org_name=org_config.name, github_id=org_config.github_id),
    )


def _credential_provider(monkeypatch) -> MagicMock:
    credential_provider = MagicMock()
    monkeypatch.setattr(
        "otterdog.config.CredentialProvider.create", lambda provider_type, defaults: credential_provider
    )
    return credential_provider


async def test_apply_never_reads_a_secret_the_organization_is_not_allowed_to_use(tmp_path, monkeypatch):
    """
    Apply aborts before reading from the credential provider a secret outside of the allowed references.
    """
    org_config, current_org = _org_config_referencing(tmp_path, "pass:bots/other-project/token")
    credential_provider = _credential_provider(monkeypatch)
    output = StringIO()
    operation = ApplyOperation(True, True, "*", False, False, False, "", False)
    client = pretend.stub(close=AsyncMock())
    _initialize_operation(
        operation, monkeypatch, output, client, current_org, secret_access_policy=_pass_policy(org_config)
    )

    result = await operation.execute(org_config)

    assert result == 1
    assert "organization 'test-project' is not allowed to reference secret 'pass:bots/other-project/token'" in (
        " ".join(output.getvalue().split())
    )
    credential_provider.get_secret.assert_not_called()


async def test_apply_fails_on_a_secret_rejected_by_the_validation(tmp_path, monkeypatch):
    """
    The validation of otterdog rejects a secret outside of the allowed references, and apply fails without applying
    or resolving anything.
    """
    org_config, current_org = _org_config_referencing(tmp_path, "pass:bots/other-project/token")
    monkeypatch.setattr(
        org_config.jsonnet_config,
        "default_org_config_for_org_id",
        lambda project_name, github_id: {"project_name": project_name, "github_id": github_id, "settings": {}},
    )
    credential_provider = _credential_provider(monkeypatch)
    output = StringIO()
    operation = ApplyOperation(True, True, "*", False, False, False, "", False)
    client = pretend.stub(close=AsyncMock())
    _initialize_operation(
        operation,
        monkeypatch,
        output,
        client,
        current_org,
        secret_access_policy=_pass_policy(org_config),
        mock_validation=False,
    )

    result = await operation.execute(org_config)

    printed = " ".join(output.getvalue().split())
    assert result == 1
    assert "references secret 'pass:bots/other-project/token' that the organization is not allowed to use" in printed
    assert "Planning aborted due to validation errors." in printed
    assert "No changes required." not in printed
    credential_provider.get_secret.assert_not_called()


async def test_a_diff_generated_without_execute_validates_with_the_policy_of_the_organization(tmp_path, monkeypatch):
    """
    push-config and open-pull-request call generate_diff directly, without execute.
    """
    org_config, _ = _org_config_referencing(tmp_path, "pass:bots/other-project/token")
    monkeypatch.setattr(
        org_config.jsonnet_config,
        "default_org_config_for_org_id",
        lambda project_name, github_id: {"project_name": project_name, "github_id": github_id, "settings": {}},
    )
    output = StringIO()
    operation = LocalPlanOperation("-BASE", "*", False, False, False, "")
    client = pretend.stub(close=AsyncMock())
    _initialize_operation(
        operation, monkeypatch, output, client, secret_access_policy=_pass_policy(org_config), mock_validation=False
    )

    result = await operation.generate_diff(org_config)

    assert result == 1
    assert "references secret 'pass:bots/other-project/token' that the organization is not allowed to use" in (
        " ".join(output.getvalue().split())
    )


async def test_apply_fails_when_the_validation_fails(tmp_path, monkeypatch):
    """
    Apply reports validation errors as a failure, not as an organization without changes.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True)
    validation_status = ValidationStatus()
    validation_status.errors = 2
    output = StringIO()
    operation = ApplyOperation(True, True, "*", False, False, False, "", False)
    client = pretend.stub(close=AsyncMock())
    _initialize_operation(operation, monkeypatch, output, client, validation_status=validation_status)

    result = await operation.execute(org_config)

    assert result == 2
    assert "No changes required." not in output.getvalue()


async def test_check_status_reports_the_status_of_matching_configurations(tmp_path, monkeypatch):
    """
    Check-status exposes a valid, in-sync result when the desired and live configurations match.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True, base_differs=False)
    expected_org = GitHubOrganization.load_from_file(org_config.github_id, org_config.jsonnet_config.org_config_file)
    output = StringIO()
    archived_check = AsyncMock(return_value=False)
    client = pretend.stub(
        close=AsyncMock(),
        rest_api=pretend.stub(org=pretend.stub(is_archived=archived_check)),
    )
    operation = CheckStatusOperation(True, "*")
    _initialize_operation(operation, monkeypatch, output, client, expected_org)

    result = await operation.execute(org_config)

    assert result == 0
    assert operation.orgs_status == [
        {
            "org_id": "test-org",
            "is_archived": False,
            "validation_status": {
                "is_valid": True,
                "infos": 0,
                "warnings": 0,
                "errors": 0,
            },
            "sync_status": {
                "in_sync": True,
                "additions": 0,
                "changes": 0,
                "deletions": 0,
            },
        }
    ]
    archived_check.assert_awaited_once_with("test-org")


@pytest.mark.parametrize("delete_resources", [True, False])
def test_apply_plans_with_its_deletion_policy(delete_resources):
    """Repositories are planned with the resources that are deleted, e.g. code security configurations."""
    operation = ApplyOperation(True, True, "*", False, False, False, "", delete_resources)

    assert operation.delete_resources() is delete_resources


def test_plan_does_not_delete_resources():
    assert PlanOperation(True, "*", False, False, False, "").delete_resources() is False


@pytest.mark.parametrize("delete_resources", [True, False])
def test_local_plan_uses_the_deletion_policy_of_the_apply_it_previews(delete_resources):
    operation = LocalPlanOperation("-BASE", "*", False, False, False, "", delete_resources=delete_resources)

    assert operation.delete_resources() is delete_resources


def _selectors(*selectors: str) -> tuple[ResourceSelector, ...]:
    return tuple(ResourceSelector.parse(x) for x in selectors)


@pytest.mark.parametrize("delete_resources", [True, False])
def test_live_patch_context_only_deletes_with_delete_resources(tmp_path, delete_resources):
    _, current_org = _org_config_with_live_variables(tmp_path)
    context = LivePatchContext(
        "test-org",
        "*",
        False,
        False,
        "*",
        None,
        pretend.stub(),
        delete_resources=delete_resources,
        delete_filter=_selectors("org_variable"),
    )
    repository = current_org.repositories[0]

    assert context.deletes(current_org.variables[0]) is delete_resources
    assert context.deletes(repository.variables[0], repository) is False


def _org_config_with_live_variables(tmp_path: Path, base_differs: bool = False):
    """
    Returns an organization config whose live configuration has an organization variable and a repository variable
    that the desired configuration does not define, and the current organization.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True, base_differs=base_differs)
    base_file = Path(f"{org_config.jsonnet_config.org_config_file}-BASE")
    current_data = json.loads(base_file.read_text(encoding="utf-8"))
    current_data["variables"] = [
        {"name": "ORG_VARIABLE", "value": "org", "visibility": "public", "selected_repositories": []}
    ]
    current_data["repositories"][0]["variables"] = [{"name": "REPO_VARIABLE", "value": "repo"}]
    base_file.write_text(json.dumps(current_data), encoding="utf-8")
    return org_config, GitHubOrganization.load_from_file(org_config.github_id, str(base_file))


async def _apply_with_live_variables(
    tmp_path, monkeypatch, delete_resources: bool, delete_filter: tuple[str, ...], base_differs: bool = False
) -> tuple[str, pretend.stub]:
    """Applies a configuration without the live variables, and returns the output and the GitHub client."""
    org_config, current_org = _org_config_with_live_variables(tmp_path, base_differs)
    output = StringIO()
    operation = ApplyOperation(
        True, True, "*", False, False, False, "", delete_resources, delete_filter=_selectors(*delete_filter)
    )
    client = pretend.stub(
        close=AsyncMock(),
        delete_org_variable=AsyncMock(),
        delete_repo_variable=AsyncMock(),
        update_repo=AsyncMock(),
        get_skipped_repository_reason=lambda org_id, repo_name: None,
    )
    _initialize_operation(operation, monkeypatch, output, client, current_org)
    # displays the warnings of the operation
    operation.init(operation.config, IndentingPrinter(output, log_level=LogLevel.WARN))

    assert await operation.execute(org_config) == 0
    return output.getvalue(), client


async def test_apply_with_delete_filter_only_applies_the_selected_deletions(tmp_path, monkeypatch):
    """
    The other deletions and the other changes, here of the description of a repository, are skipped and not
    displayed.
    """
    output, client = await _apply_with_live_variables(tmp_path, monkeypatch, True, ("org_*",), base_differs=True)

    client.delete_org_variable.assert_awaited_once_with("test-org", "ORG_VARIABLE")
    client.delete_repo_variable.assert_not_awaited()
    client.update_repo.assert_not_awaited()
    assert 'remove org_variable[name="ORG_VARIABLE"]' in output
    assert "REPO_VARIABLE" not in output
    assert "description" not in output
    assert "0 added, 0 changed, 1 deleted, 2 skipped." in output
    assert "Warning" not in output


@pytest.mark.parametrize(
    "selector",
    [
        'repo_variable[name="REPO_VARIABLE"]',
        "repo_variable[name=REPO_*]",
        'repo_variable[name="REPO_*", repository=".eclipsefdn-private"]',
        "repo_variable[repository=.eclipsefdn-*]",
    ],
)
async def test_apply_with_delete_filter_selects_resources_by_key(tmp_path, monkeypatch, selector):
    output, client = await _apply_with_live_variables(tmp_path, monkeypatch, True, (selector,))

    client.delete_org_variable.assert_not_awaited()
    client.delete_repo_variable.assert_awaited_once()
    assert "0 added, 0 changed, 1 deleted, 1 skipped." in output


@pytest.mark.parametrize(
    ("delete_resources", "summary"),
    [
        (True, "0 added, 1 changed, 2 deleted."),
        # nothing is deleted
        (False, "1 changed, 2 live resources ignored."),
    ],
)
async def test_apply_without_delete_filter_keeps_its_deletion_policy(tmp_path, monkeypatch, delete_resources, summary):
    output, client = await _apply_with_live_variables(tmp_path, monkeypatch, delete_resources, (), base_differs=True)

    assert client.delete_org_variable.await_count == int(delete_resources)
    assert client.delete_repo_variable.await_count == int(delete_resources)
    client.update_repo.assert_awaited_once()
    assert 'remove org_variable[name="ORG_VARIABLE"]' in output
    assert 'remove repo_variable[name="REPO_VARIABLE"' in output
    assert summary in output
    assert "skipped" not in output


@pytest.mark.parametrize("selector", ["org_variables", 'org_variable[name="OTHER"]', "org_variable[nme=ORG_VARIABLE]"])
async def test_apply_warns_about_a_delete_filter_selecting_no_resource_to_delete(tmp_path, monkeypatch, selector):
    """
    A delete filter with a typo deletes nothing, which is reported instead of silently ignored.
    """
    output, client = await _apply_with_live_variables(tmp_path, monkeypatch, True, (selector,))

    client.delete_org_variable.assert_not_awaited()
    client.delete_repo_variable.assert_not_awaited()
    assert f"no resource to delete matches the delete filter '{selector}'." in output
    assert "No changes required." in output
    assert "2 other change(s) are skipped, only the deletions selected by '--delete-filter' are applied." in output


@pytest.mark.parametrize("delete_filter", [("org_variable",), ()])
def test_local_apply_uses_the_delete_filter(delete_filter):
    operation = LocalApplyOperation(
        "-BASE", True, True, "*", False, False, False, "", True, delete_filter=_selectors(*delete_filter)
    )

    assert [str(x) for x in operation.delete_filter()] == list(delete_filter)


_ENVIRONMENT = {
    "name": "prod",
    "wait_timer": 0,
    "reviewers": [],
    "prevent_self_review": False,
    "deployment_branch_policy": "all",
    "branch_policies": [],
}


def _org_config_with_renamed_repository(tmp_path: Path) -> tuple[OrganizationConfig, str]:
    """
    Returns an organization config whose desired configuration renames a repository to 'new-name' with an alias,
    and whose live repository has a variable and an environment variable that the desired configuration does not
    define, and the current name of the repository.
    """
    org_config = _create_org_config(tmp_path, with_config_files=True, base_differs=False)
    config_file = Path(org_config.jsonnet_config.org_config_file)

    expected_data = json.loads(config_file.read_text(encoding="utf-8"))
    current_name = expected_data["repositories"][0]["name"]
    expected_data["repositories"][0].update(name="new-name", aliases=[current_name], environments=[_ENVIRONMENT])
    config_file.write_text(json.dumps(expected_data), encoding="utf-8")

    base_file = Path(f"{config_file}-BASE")
    current_data = json.loads(base_file.read_text(encoding="utf-8"))
    current_data["repositories"][0].update(
        variables=[{"name": "REPO_VARIABLE", "value": "repo"}],
        environments=[{**_ENVIRONMENT, "variables": [{"name": "ENV_VARIABLE", "value": "env"}]}],
    )
    base_file.write_text(json.dumps(current_data), encoding="utf-8")
    return org_config, current_name


async def _apply_to_renamed_repository(
    tmp_path, monkeypatch, local: bool, delete_filter: tuple[str, ...]
) -> tuple[str, pretend.stub, str]:
    """
    Applies with deletions enabled a configuration renaming a repository, with apply or local-apply, and returns the
    output, the GitHub client and the current name of the repository.
    """
    org_config, current_name = _org_config_with_renamed_repository(tmp_path)
    selectors = _selectors(*delete_filter)
    current_org = None
    if local:
        operation: ApplyOperation = LocalApplyOperation(
            "-BASE", True, True, "*", False, False, False, "", True, delete_filter=selectors
        )
    else:
        operation = ApplyOperation(True, True, "*", False, False, False, "", True, delete_filter=selectors)
        current_org = GitHubOrganization.load_from_file(
            org_config.github_id, f"{org_config.jsonnet_config.org_config_file}-BASE"
        )
    client = pretend.stub(
        close=AsyncMock(),
        update_repo=AsyncMock(),
        delete_repo_variable=AsyncMock(),
        delete_environment_variable=AsyncMock(),
        get_skipped_repository_reason=lambda org_id, repo_name: None,
    )
    output = StringIO()
    _initialize_operation(operation, monkeypatch, output, client, current_org)

    assert await operation.execute(org_config) == 0
    return output.getvalue(), client, current_name


_APPLY_VARIANTS = pytest.mark.parametrize("local", [False, True], ids=["apply", "local-apply"])


@_APPLY_VARIANTS
@pytest.mark.parametrize("selector", ["repo_variable", "repo_variable[repository=.eclipsefdn-*]"])
async def test_apply_with_delete_filter_deletes_the_resources_of_a_renamed_repository_by_its_current_name(
    tmp_path, monkeypatch, local, selector
):
    """
    The renaming of a repository is skipped with a delete filter, the selected deletions of its resources target the
    repository with its current name, by which they are also selected and displayed.
    """
    output, client, current_name = await _apply_to_renamed_repository(tmp_path, monkeypatch, local, (selector,))

    client.update_repo.assert_not_awaited()
    client.delete_repo_variable.assert_awaited_once_with("test-org", current_name, "REPO_VARIABLE")
    client.delete_environment_variable.assert_not_awaited()
    assert f'remove repo_variable[name="REPO_VARIABLE", repository={current_name}]' in output
    assert "new-name" not in output


@_APPLY_VARIANTS
async def test_apply_with_delete_filter_deletes_the_environment_resources_of_a_renamed_repository(
    tmp_path, monkeypatch, local
):
    _, client, current_name = await _apply_to_renamed_repository(tmp_path, monkeypatch, local, ("env_variable",))

    client.update_repo.assert_not_awaited()
    client.delete_environment_variable.assert_awaited_once_with("test-org", current_name, "prod", "ENV_VARIABLE")
    client.delete_repo_variable.assert_not_awaited()


@_APPLY_VARIANTS
async def test_apply_with_delete_filter_does_not_select_a_renamed_repository_by_its_new_name(
    tmp_path, monkeypatch, local
):
    output, client, _ = await _apply_to_renamed_repository(
        tmp_path, monkeypatch, local, ("repo_variable[repository=new-name]",)
    )

    client.delete_repo_variable.assert_not_awaited()
    assert "No changes required." in output


@_APPLY_VARIANTS
async def test_apply_without_delete_filter_deletes_the_resources_of_a_renamed_repository_by_its_new_name(
    tmp_path, monkeypatch, local
):
    """Without delete filter, the repository is renamed before the deletions of its resources."""
    _, client, current_name = await _apply_to_renamed_repository(tmp_path, monkeypatch, local, ())

    assert client.update_repo.await_args.args[1] == current_name
    assert client.update_repo.await_args.args[2]["name"] == "new-name"
    client.delete_repo_variable.assert_awaited_once_with("test-org", "new-name", "REPO_VARIABLE")
    client.delete_environment_variable.assert_awaited_once_with("test-org", "new-name", "prod", "ENV_VARIABLE")


async def test_delete_filter_treats_a_repository_to_unarchive_as_still_archived(tmp_path, monkeypatch):
    """
    Given a live archived repository with a branch protection rule and a variable, and a configuration that
    unarchives it and removes both,
    when `apply --delete-resources --delete-filter repo_variable --delete-filter branch_protection_rule` runs,
    then only the selected deletions are applied: the unarchiving is a change, not a deletion, so the filter skips
    it, no `update_repo` is sent, and the repository stays archived. The deletions therefore have to work on an
    archived repository:
    - the variable is deleted. Observed (test organization, 2026-12-19): DELETE of a variable of an archived
      repository → 204.
    - the branch protection rule is not deleted. Observed: deleteBranchProtectionRule on an archived repository →
      GraphQL error "Repository is archived".
    """
    # Given
    org_config = _create_org_config(tmp_path, with_config_files=True, base_differs=False)
    base_file = Path(f"{org_config.jsonnet_config.org_config_file}-BASE")
    current_data = json.loads(base_file.read_text(encoding="utf-8"))
    bpr = json.loads((Path(__file__).parents[1] / "models" / "resources" / "otterdog-bpr.json").read_text("utf-8"))
    current_data["repositories"][0].update(
        archived=True,
        branch_protection_rules=[bpr],
        variables=[{"name": "REPO_VARIABLE", "value": "repo"}],
    )
    base_file.write_text(json.dumps(current_data), encoding="utf-8")
    current_org = GitHubOrganization.load_from_file(org_config.github_id, str(base_file))

    operation = ApplyOperation(
        True,
        True,
        "*",
        False,
        False,
        False,
        "",
        True,
        delete_filter=_selectors("repo_variable", "branch_protection_rule"),
    )
    client = pretend.stub(
        close=AsyncMock(),
        update_repo=AsyncMock(),
        delete_repo_variable=AsyncMock(),
        delete_branch_protection_rule=AsyncMock(),
        get_skipped_repository_reason=lambda org_id, repo_name: None,
    )
    _initialize_operation(operation, monkeypatch, StringIO(), client, current_org)

    # When
    assert await operation.execute(org_config) == 0

    # Then
    # the unarchiving is not a deletion, so the delete filter skips it
    client.update_repo.assert_not_awaited()
    # GitHub accepts the deletion of a variable of an archived repository
    client.delete_repo_variable.assert_awaited_once_with("test-org", ".eclipsefdn-private", "REPO_VARIABLE")
    # GitHub rejects the deletion of a branch protection rule of an archived repository
    client.delete_branch_protection_rule.assert_not_awaited()
