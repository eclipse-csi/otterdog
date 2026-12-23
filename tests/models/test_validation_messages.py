#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""
The validation messages are printed as markup of rich: the values of the configuration in them must be escaped, as
'[bot]' is not printed otherwise, and '[/x]' makes the output fail.
"""

from importlib.resources import files
from io import StringIO
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pretend import stub

from otterdog.models import ModelObject, ValidationContext
from otterdog.models.branch_protection_rule import BranchProtectionRule
from otterdog.models.custom_property import CustomProperty
from otterdog.models.environment import Environment
from otterdog.models.github_organization import GitHubOrganization
from otterdog.models.organization_actions_policy import OrganizationActionsPolicy
from otterdog.models.organization_code_security_configuration import OrganizationCodeSecurityConfiguration
from otterdog.models.organization_secret import OrganizationSecret
from otterdog.models.organization_settings import OrganizationSettings
from otterdog.models.organization_variable import OrganizationVariable
from otterdog.models.organization_workflow_settings import OrganizationWorkflowSettings
from otterdog.models.repo_ruleset import RepositoryRuleset
from otterdog.models.repository import Repository
from otterdog.models.team import Team
from otterdog.utils import ExclusionPatterns, IndentingPrinter, jsonnet_evaluate_snippet

DEFAULTS = files("otterdog").joinpath("resources", "defaults", "otterdog-defaults.libsonnet")


def evaluate(expression: str) -> dict[str, Any]:
    return jsonnet_evaluate_snippet(f"local orgs = import '{DEFAULTS}'; {expression}")


def print_errors(messages: list[str]) -> str:
    output = StringIO()
    printer = IndentingPrinter(output)
    for message in messages:
        printer.print_error(message)
    return output.getvalue()


def printed_messages(
    model: ModelObject, exclude_teams_pattern: ExclusionPatterns | None = None, plan: str = "enterprise"
) -> str:
    """Returns the validation messages of an object as printed on the console."""
    settings = OrganizationSettings.from_model_data(evaluate(f"orgs.newOrg('my-org').settings {{ plan: '{plan}' }}"))
    context = ValidationContext(
        root_object=stub(settings=settings, repositories=[]),
        secret_resolver=stub(is_supported_secret_provider=lambda _: True),
        template_dir="",
        org_members=set(),
        default_team_names=set(),
        exclude_teams_pattern=exclude_teams_pattern,
    )
    parent = stub(
        github_id="my-org",
        settings=settings,
        environments=[],
        private=True,
        get_model_header=lambda _=None: "parent",
        get_code_security_configuration=lambda _: None,
        is_keyed=lambda: False,
    )
    model.validate(context, parent)

    return print_errors([message for _, message in context.validation_failures])


@pytest.mark.parametrize(
    ("model_class", "expression"),
    [
        (BranchProtectionRule, f"newBranchProtectionRule('main') {{ {extension} }}")
        for extension in (
            "requires_pull_request: false, bypass_pull_request_allowances: ['a[/b]']",
            "review_dismissal_allowances: ['a[/b]']",
            "allows_force_pushes: true, bypass_force_push_allowances: ['a[/b]']",
            "requires_status_checks: false, required_status_checks: ['a[/b]']",
            "required_deployment_environments: ['a[/b]']",
            "requires_deployments: true, required_deployment_environments: ['a[/b]']",
            "push_restrictions: ['a[/b]']",
        )
    ]
    + [
        (RepositoryRuleset, f"newRepoRuleset('main') {{ {extension} }}")
        for extension in (
            "include_refs: ['a[/b]']",
            "exclude_refs: ['a[/b]']",
            "target: 'tag', include_refs: ['a[/b]']",
            "target: 'tag', exclude_refs: ['a[/b]']",
            "required_deployment_environments: ['a[/b]']",
            "requires_deployments: true, required_deployment_environments: ['a[/b]']",
            "required_code_scanning: orgs.newCodeScanning() { code_scanning_tools: ['a[/b]'] }",
            "required_code_scanning: orgs.newCodeScanning() { code_scanning_tools: ['tool:a[/b]:none'] }",
            "required_code_scanning: orgs.newCodeScanning() { code_scanning_tools: ['tool:none:a[/b]'] }",
            "required_workflows: orgs.newWorkflows() { workflows: ['a[/b]'] }",
            "required_workflows: orgs.newWorkflows() { workflows: ['my-org/my-repo:a[/b]'] }",
            "required_workflows: orgs.newWorkflows() { workflows: ['1:a[/b]'] }",
            "target: 'push', restricted_file_paths: ['a[/b]' + std.repeat('x', 200)]",
            "target: 'push', restricted_file_paths_exceptions: ['a[/b]']",
        )
    ]
    + [
        (CustomProperty, f"newCustomProperty('property') {{ {extension} }}")
        for extension in (
            "value_type: 'single_select', default_value: ['a[/b]'], allowed_values: ['a[/b]']",
            "value_type: 'single_select', default_value: 'a[/b]', allowed_values: ['value']",
            "value_type: 'single_select', default_value: 'value', allowed_values: ['a[/b]']",
            "value_type: 'multi_select', default_value: ['a[/b]'], allowed_values: ['value']",
            "value_type: 'multi_select', default_value: ['value'], allowed_values: ['a[/b]']",
        )
    ]
    + [
        (Repository, f"newRepo('my-repo') {{ {extension} }}")
        for extension in (
            "topics: ['a[/b]']",
            "custom_properties: { 'a[/b]': 'value' }",
            "team_permissions: { 'a[/b]': 'unknown' }",
            "default_branch: 'a[/b]', gh_pages_build_type: 'workflow'",
            "gh_pages_build_type: 'legacy', gh_pages_source_path: 'a[/b]'",
            "gh_pages_build_type: 'workflow', gh_pages_cname: 'a[/b]'",
            "code_scanning_default_languages: ['a[/b]']",
            "forked_repository: 'a[/b]'",
            "code_security_configuration: 'a[/b]'",
        )
    ]
    + [
        (Environment, "newEnvironment('env') { branch_policies: ['a[/b]'] }"),
        (OrganizationActionsPolicy, "newOrgActionsPolicy('policy') { include_repo_names: ['a[/b]'] }"),
        (OrganizationActionsPolicy, "newOrgActionsPolicy('policy') { allowed_actors: ['a[/b]'] }"),
        (OrganizationActionsPolicy, "newOrgActionsPolicy('policy') { allowed_events: ['a[/b]'] }"),
        (
            OrganizationCodeSecurityConfiguration,
            "newOrgCodeSecurityConfiguration('config') { secret_scanning_delegated_bypass_reviewers: ['a[/b]'] }",
        ),
        (OrganizationSecret, "newOrgSecret('SECRET') { value: 'pass:x', selected_repositories: ['a[/b]'] }"),
        (OrganizationSecret, "newOrgSecret('a[/b]') { value: 'pass:x' }"),
        (OrganizationVariable, "newOrgVariable('VARIABLE') { value: 'x', selected_repositories: ['a[/b]'] }"),
        (OrganizationVariable, "newOrgVariable('a[/b]') { value: 'x' }"),
        (
            OrganizationSettings,
            "newOrg('my-org').settings { immutable_releases_selected_repositories: ['a[/b]'] }",
        ),
        (
            OrganizationWorkflowSettings,
            "newOrg('my-org').settings.workflows { enabled_repositories: 'all', selected_repositories: ['a[/b]'] }",
        ),
        (
            OrganizationWorkflowSettings,
            "newOrg('my-org').settings.workflows { allowed_actions: 'all', allow_action_patterns: ['a[/b]'] }",
        ),
        (Team, "newTeam('team') { skip_members: true, members: ['a[/b]'] }"),
        (Team, "newTeam('team') { external_group_id: 1, members: ['a[/b]'] }"),
        (Team, "newTeam('team') { skip_non_organization_members: true, members: ['a[/b]'] }"),
        (Team, "newTeam('team') { local sync = orgs.newTeamSync('a[/b]') { name: 'x' }, team_sync: [sync, sync] }"),
    ],
)
def test_values_with_brackets_are_printed(model_class, expression):
    assert "a[/b]" in printed_messages(model_class.from_model_data(evaluate(f"orgs.{expression}")))


def test_bot_accounts_are_printed():
    rule = BranchProtectionRule.from_model_data(
        evaluate("orgs.newBranchProtectionRule('main') { push_restrictions: ['@dependabot[bot]'] }")
    )
    assert "'push_restrictions' is set to '['@dependabot[bot]']'" in printed_messages(rule)


def test_backslash_at_the_end_is_printed_once():
    expression = "orgs.newRepo('my-repo') { gh_pages_build_type: 'legacy', gh_pages_source_path: 'a\\\\' }"
    assert "'a\\'" in printed_messages(Repository.from_model_data(evaluate(expression)))


def test_format_of_required_workflows_is_printed():
    ruleset = RepositoryRuleset.from_model_data(
        evaluate("orgs.newRepoRuleset('main') { required_workflows: orgs.newWorkflows() { workflows: ['build.yml'] } }")
    )
    assert "'owner/repository:path[@ref][#sha]'" in printed_messages(ruleset)


def test_team_exclusion_pattern_is_printed():
    team = Team.from_model_data(evaluate("orgs.newTeam('project-a')"))
    assert "exclusion pattern 'project-[a-z]+'" in printed_messages(team, ExclusionPatterns(["project-[a-z]+"]))


def test_team_name_not_allowed_is_printed():
    team = Team.from_model_data(evaluate("orgs.newTeam('a[/b]')"))
    assert "'name' of value 'a[/b]', which is not allowed" in printed_messages(team, ExclusionPatterns(["a"]))


def test_default_branch_of_organization_site_is_printed():
    repo = Repository.from_model_data(evaluate("orgs.newRepo('my-org.github.io') { default_branch: 'a[/b]' }"))
    assert '"a[/b]"' in printed_messages(repo)


@pytest.mark.parametrize("languages", [{"Python": 100}, RuntimeError("a[/b]")])
async def test_code_scanning_languages_are_printed(languages):
    repo = Repository.from_model_data(
        evaluate(
            "orgs.newRepo('my-repo') { code_scanning_default_setup_enabled: true, "
            "code_scanning_default_languages: ['a[/b]'] }"
        )
    )
    messages: list[str] = []
    context = stub(
        provider=stub(rest_api=stub(repo=stub(get_languages=AsyncMock(side_effect=[languages])))),
        add_failure=lambda _, message: messages.append(message),
    )
    await repo.validate_code_scanning_languages(context, stub(github_id="my-org"))

    assert "a[/b]" in print_errors(messages)


def test_default_code_security_configuration_is_printed():
    organization = GitHubOrganization.from_model_data(
        evaluate(
            "orgs.newOrg('my-org') { settings+: { default_code_security_configurations_disabled: false }, "
            "code_security_configurations: [orgs.newOrgCodeSecurityConfiguration(name) { default_for_new_repos: 'all' } "
            "for name in ['a[/b]', 'other']] }"
        )
    )
    messages = printed_messages(
        stub(validate=lambda context, _: organization._validate_default_code_security_configurations(context))
    )
    assert "code security configuration 'a[/b]' is already the default" in messages


async def test_plan_is_printed():
    organization = GitHubOrganization.from_model_data(
        evaluate(
            "orgs.newOrg('my-org') { settings+: { plan: 'a[/b]' }, "
            "roles: [orgs.newOrgRole('role')], rulesets: [orgs.newOrgRuleset('main')] }"
        )
    )
    context = await organization.validate(
        stub(exclude_teams_pattern=None),
        stub(template_dir="", default_org_config_for_org_id=lambda *_: evaluate("orgs.newOrg('my-org')")),
        stub(is_supported_secret_provider=lambda _: True),
        None,
    )

    messages = print_errors([message for _, message in context.validation_failures])
    assert messages.count("currently on a 'a[/b]' plan.") == 2


def test_plan_is_printed_for_a_ruleset():
    ruleset = evaluate("orgs.newRepoRuleset('main') { requires_license_compliance_scanning: true }")
    messages = printed_messages(RepositoryRuleset.from_model_data(ruleset), plan="a[/b]")
    assert "currently using 'a[/b]' plan." in messages


def test_property_required_by_a_policy_is_printed():
    messages: list[str] = []
    context = stub(add_failure=lambda _, message: messages.append(message))
    repo = Repository.from_model_data(evaluate("orgs.newRepo('my-repo') { description: 'a[/b]' }"))
    ValidationContext.property_equals(context, repo, "description", "c[/d]")

    assert "has 'description' set to 'a[/b]' but 'c[/d]' is required." in print_errors(messages)
