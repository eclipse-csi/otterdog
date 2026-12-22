#  *******************************************************************************
#  Copyright (c) 2023-2025 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import os
import re
from functools import partial
from io import StringIO
from typing import TYPE_CHECKING, Any, TypeVar, cast

from importlib_resources import as_file, files
from jsonbender import F, Forall, OptionalS, S, bend  # type: ignore

from otterdog import resources
from otterdog.logging import get_logger
from otterdog.models import (
    EmbeddedModelObject,
    FailureType,
    LivePatch,
    LivePatchContext,
    LivePatchHandler,
    LivePatchType,
    ModelObject,
    PatchContext,
    ValidationContext,
)
from otterdog.models.branch_protection_rule import BranchProtectionRule
from otterdog.models.custom_property import CustomProperty
from otterdog.models.environment import Environment
from otterdog.models.environment_secret import EnvironmentSecret
from otterdog.models.environment_variable import EnvironmentVariable
from otterdog.models.organization_actions_policy import OrganizationActionsPolicy
from otterdog.models.organization_code_security_configuration import (
    CodeSecurityConfigurationPlan,
    OrganizationCodeSecurityConfiguration,
)
from otterdog.models.organization_codespaces_secret import OrganizationCodespacesSecret
from otterdog.models.organization_dependabot_secret import OrganizationDependabotSecret
from otterdog.models.organization_role import OrganizationRole
from otterdog.models.organization_ruleset import OrganizationRuleset
from otterdog.models.organization_secret import OrganizationSecret
from otterdog.models.organization_settings import OrganizationSettings
from otterdog.models.organization_variable import OrganizationVariable
from otterdog.models.organization_webhook import OrganizationWebhook
from otterdog.models.repo_actions_policy import RepositoryActionsPolicy
from otterdog.models.repo_codespaces_secret import RepositoryCodespacesSecret
from otterdog.models.repo_dependabot_secret import RepositoryDependabotSecret
from otterdog.models.repo_ruleset import RepositoryRuleset
from otterdog.models.repo_secret import RepositorySecret
from otterdog.models.repo_variable import RepositoryVariable
from otterdog.models.repo_webhook import RepositoryWebhook
from otterdog.models.repo_workflow_settings import RepositoryWorkflowSettings
from otterdog.models.repository import Repository
from otterdog.models.team import Team
from otterdog.models.team_sync import TeamSync
from otterdog.providers.github.rest.secret_client import SecretScope, SecretsNotAvailableError
from otterdog.utils import (
    IndentingPrinter,
    associate_by_key,
    debug_times,
    is_set_and_present,
    is_set_and_valid,
    jsonnet_evaluate_file,
    task_group,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator

    from otterdog.config import JsonnetConfig, OtterdogConfig, SecretResolver
    from otterdog.credentials.secret_access_policy import SecretAccessPolicy
    from otterdog.models import Change
    from otterdog.models.ruleset import WorkflowsSettings
    from otterdog.providers.github import GitHubProvider
    from otterdog.utils import ExclusionPatterns

_ORG_SCHEMA = json.loads(files(resources).joinpath("schemas/organization.json").read_text())

_logger = get_logger(__name__)

# the maximum number of repositories whose data are retrieved concurrently
_MAX_CONCURRENT_REPOS = 50

MT = TypeVar("MT", bound=ModelObject)


def _additional_properties(error: Any) -> list[str]:
    """Returns the names of the properties of an 'additionalProperties' error of the json schema validation."""

    properties = error.schema.get("properties", {})
    patterns = error.schema.get("patternProperties", {})
    return [
        name
        for name in error.instance
        if name not in properties and not any(re.search(pattern, name) for pattern in patterns)
    ]


def _configured_keys(model_object: EmbeddedModelObject) -> set[str]:
    """
    Returns the field names of an embedded model object that have a real, non-null value.

    Unlike ``keys()``, this also excludes fields that are set to ``None`` because the jsonnet
    default template declares them as ``null`` (jsonnet object inheritance means every derived
    object ends up with that key present, even when not explicitly configured).
    """
    keys = model_object.keys()
    return {k for k in keys if is_set_and_valid(model_object.__getattribute__(k))}


@dataclasses.dataclass
class GitHubOrganization:
    """
    Represents a GitHub Organization with its associated resources.
    """

    project_name: str
    github_id: str
    settings: OrganizationSettings
    roles: list[OrganizationRole] = dataclasses.field(default_factory=list)
    teams: list[Team] = dataclasses.field(default_factory=list)
    webhooks: list[OrganizationWebhook] = dataclasses.field(default_factory=list)
    secrets: list[OrganizationSecret] = dataclasses.field(default_factory=list)
    # GitHub exposes Dependabot and Codespaces secrets through separate APIs;
    # keep their model collections distinct from Actions secrets accordingly.
    dependabot_secrets: list[OrganizationDependabotSecret] = dataclasses.field(default_factory=list)
    codespaces_secrets: list[OrganizationCodespacesSecret] = dataclasses.field(default_factory=list)
    variables: list[OrganizationVariable] = dataclasses.field(default_factory=list)
    rulesets: list[OrganizationRuleset] = dataclasses.field(default_factory=list)
    code_security_configurations: list[OrganizationCodeSecurityConfiguration] = dataclasses.field(default_factory=list)
    actions_policies: list[OrganizationActionsPolicy] = dataclasses.field(default_factory=list)
    repositories: list[Repository] = dataclasses.field(default_factory=list)

    _secrets_resolved: bool = False

    # retrieved from GitHub to plan the settings of repositories: all code security configurations, including the
    # ones that are not managed, e.g. GitHub recommended or of the enterprise, and the id of the configuration
    # attached to each repository, None if they were not retrieved, e.g. for an organization loaded from a file
    _live_code_security_configurations: list[OrganizationCodeSecurityConfiguration] | None = None
    _attached_code_security_configurations: dict[str, int] | None = None
    # whether the settings of the repositories were retrieved from GitHub
    _loaded_from_github: bool = False

    @property
    def secrets_resolved(self) -> bool:
        return self._secrets_resolved

    def add_role(self, role: OrganizationRole) -> None:
        self.roles.append(role)

    def get_role(self, name: str) -> OrganizationRole | None:
        return next(filter(lambda x: x.name == name, self.roles), None)  # type: ignore

    def set_roles(self, roles: list[OrganizationRole]) -> None:
        self.roles = roles

    def add_team(self, team: Team) -> None:
        self.teams.append(team)

    def get_team(self, name: str) -> Team | None:
        return next(filter(lambda x: x.name == name, self.teams), None)  # type: ignore

    def set_teams(self, teams: list[Team]) -> None:
        self.teams = teams

    async def remove_excluded_teams(
        self,
        project_name: str,
        jsonnet_config: JsonnetConfig,
        exclude_teams: ExclusionPatterns | None,
        provider: GitHubProvider,
        expected_org: GitHubOrganization | None,
    ) -> None:
        """
        Removes the teams whose slug matches the exclusion patterns and that neither the default configuration
        nor the expected organization declare. Such teams are managed outside otterdog and therefore not loaded
        from GitHub either, see load_from_provider: removing them from the configuration must not delete them.

        The teams that the expected organization still declares are kept, so that an unchanged team is not
        planned to be added.

        A team loaded from a configuration has no slug: it is looked up on GitHub from the name of the team,
        and the name is matched for a team that does not exist on GitHub.
        """
        if exclude_teams is None or len(self.teams) == 0:
            return

        default_org = GitHubOrganization.from_model_data(
            jsonnet_config.default_org_config_for_org_id(project_name, self.github_id)
        )
        removed_teams = [
            team
            for team in self.teams
            if default_org.get_team(team.name) is None
            and (expected_org is None or expected_org.get_team(team.name) is None)
        ]
        if len(removed_teams) == 0:
            return

        github_slugs: dict[str, str] = {}
        if any(not is_set_and_present(team.slug) for team in removed_teams):
            github_slugs = {team["name"]: team["slug"] for team in await provider.get_org_teams(self.github_id)}

        def get_slug(team: Team) -> str:
            return team.slug if is_set_and_present(team.slug) else github_slugs.get(team.name, team.name)

        excluded_team_names = {team.name for team in removed_teams if exclude_teams.match(get_slug(team))}
        self.teams = [team for team in self.teams if team.name not in excluded_team_names]

    def add_webhook(self, webhook: OrganizationWebhook) -> None:
        self.webhooks.append(webhook)

    def get_webhook(self, url: str) -> OrganizationWebhook | None:
        return next(filter(lambda x: x.url == url, self.webhooks), None)  # type: ignore

    def set_webhooks(self, webhooks: list[OrganizationWebhook]) -> None:
        self.webhooks = webhooks

    def add_secret(self, secret: OrganizationSecret) -> None:
        self.secrets.append(secret)

    def get_secret(self, name: str) -> OrganizationSecret | None:
        return next(filter(lambda x: x.name == name, self.secrets), None)  # type: ignore

    def set_secrets(self, secrets: list[OrganizationSecret]) -> None:
        self.secrets = secrets

    def add_dependabot_secret(self, secret: OrganizationDependabotSecret) -> None:
        self.dependabot_secrets.append(secret)

    def get_dependabot_secret(self, name: str) -> OrganizationDependabotSecret | None:
        return next(filter(lambda x: x.name == name, self.dependabot_secrets), None)

    def set_dependabot_secrets(self, secrets: list[OrganizationDependabotSecret]) -> None:
        self.dependabot_secrets = secrets

    def add_codespaces_secret(self, secret: OrganizationCodespacesSecret) -> None:
        self.codespaces_secrets.append(secret)

    def get_codespaces_secret(self, name: str) -> OrganizationCodespacesSecret | None:
        return next(filter(lambda x: x.name == name, self.codespaces_secrets), None)

    def set_codespaces_secrets(self, secrets: list[OrganizationCodespacesSecret]) -> None:
        self.codespaces_secrets = secrets

    def add_variable(self, variable: OrganizationVariable) -> None:
        self.variables.append(variable)

    def get_variable(self, name: str) -> OrganizationVariable | None:
        return next(filter(lambda x: x.name == name, self.variables), None)  # type: ignore

    def set_variables(self, variables: list[OrganizationVariable]) -> None:
        self.variables = variables

    def add_ruleset(self, ruleset: OrganizationRuleset) -> None:
        self.rulesets.append(ruleset)

    def get_ruleset(self, name: str) -> OrganizationRuleset | None:
        return next(filter(lambda x: x.name == name, self.rulesets), None)  # type: ignore

    def set_rulesets(self, rulesets: list[OrganizationRuleset]) -> None:
        self.rulesets = rulesets

    def add_actions_policy(self, policy: OrganizationActionsPolicy) -> None:
        self.actions_policies.append(policy)

    def get_actions_policy(self, name: str) -> OrganizationActionsPolicy | None:
        return next(filter(lambda x: x.name == name, self.actions_policies), None)  # type: ignore

    def set_actions_policies(self, policies: list[OrganizationActionsPolicy]) -> None:
        self.actions_policies = policies

    def add_code_security_configuration(self, configuration: OrganizationCodeSecurityConfiguration) -> None:
        self.code_security_configurations.append(configuration)

    def get_code_security_configuration(self, name: str) -> OrganizationCodeSecurityConfiguration | None:
        return next(filter(lambda x: x.name == name, self.code_security_configurations), None)  # type: ignore

    def set_code_security_configurations(self, configurations: list[OrganizationCodeSecurityConfiguration]) -> None:
        self.code_security_configurations = configurations

    @property
    def live_code_security_configurations(self) -> list[OrganizationCodeSecurityConfiguration] | None:
        return self._live_code_security_configurations

    def set_live_code_security_configurations(
        self, configurations: list[OrganizationCodeSecurityConfiguration]
    ) -> None:
        self._live_code_security_configurations = configurations

    @property
    def attached_code_security_configurations(self) -> dict[str, int] | None:
        return self._attached_code_security_configurations

    def set_attached_code_security_configurations(self, attached_configurations: dict[str, int]) -> None:
        self._attached_code_security_configurations = attached_configurations

    async def load_code_security_configuration_metadata(self, provider: GitHubProvider) -> None:
        """
        Retrieves from GitHub what is needed to plan the settings of repositories for an organization that is not
        loaded from GitHub, e.g. from a file: all code security configurations and the configuration attached to each
        repository. The configurations of the organization and its repositories are otherwise left unchanged.
        """
        configurations = [
            OrganizationCodeSecurityConfiguration.from_provider_data(self.github_id, data)
            for data in await provider.get_org_code_security_configurations(self.github_id)
        ]
        self.set_live_code_security_configurations(configurations)
        await _load_attached_code_security_configurations(self, self.github_id, provider)

    def plan_code_security_configurations(
        self,
        current_organization: GitHubOrganization,
        deletes: Callable[[OrganizationCodeSecurityConfiguration], bool],
    ) -> CodeSecurityConfigurationPlan:
        """
        Plans the code security configurations as they are once the patches are applied, to plan the settings
        of repositories: the current configurations, including the ones that are not managed or whose deletion
        is skipped, overlaid with the values managed by the expected configurations.
        """
        expected_configurations = {x.name: x for x in self.code_security_configurations}
        # the deleted configurations, the ones that are not expected and whose deletion is not skipped
        deleted_configurations = {
            x.name
            for x in current_organization.code_security_configurations
            if x.name not in expected_configurations and deletes(x)
        }

        # the configurations of the organization the patches are generated against, which are not the ones
        # retrieved from GitHub if the current organization is loaded from a file
        compared_configurations = {x.name: x for x in current_organization.code_security_configurations}

        # pairs of a current configuration and the planned one, None if it is deleted
        configurations = [
            (
                x,
                _plan_code_security_configuration(
                    x, expected_configurations.get(x.name), compared_configurations.get(x.name), deleted_configurations
                ),
            )
            for x in (
                current_organization.live_code_security_configurations
                or current_organization.code_security_configurations
            )
        ]

        managed_configurations = {
            current.name: planned
            for current, planned in configurations
            if planned is not None and current.is_organization_configuration()
        }
        # the configurations that are created
        for expected_configuration in self.code_security_configurations:
            managed_configurations.setdefault(expected_configuration.name, expected_configuration)

        attached_configurations = _get_attached_code_security_configurations(current_organization, configurations)

        return CodeSecurityConfigurationPlan(
            managed_configurations,
            {repo_name: current for repo_name, (current, _) in attached_configurations.items()},
            {repo_name: planned for repo_name, (_, planned) in attached_configurations.items()},
            self._plan_default_code_security_configurations(
                [managed_configurations[x] for x in expected_configurations],
                [planned for _, planned in configurations if planned is not None],
            ),
            update_released_settings=not current_organization._loaded_from_github,
        )

    def _plan_default_code_security_configurations(
        self,
        expected_configurations: list[OrganizationCodeSecurityConfiguration],
        current_configurations: list[OrganizationCodeSecurityConfiguration],
    ) -> dict[str, OrganizationCodeSecurityConfiguration]:
        # default configurations are removed if they are disabled
        if self.settings.default_code_security_configurations_disabled is True:
            return {}

        # an expected default configuration replaces the current one for the same visibility
        default_configurations: dict[str, OrganizationCodeSecurityConfiguration] = {}
        for configuration in [*expected_configurations, *current_configurations]:
            for visibility in configuration.get_default_visibilities():
                default_configurations.setdefault(visibility, configuration)

        return default_configurations

    def _set_costs_of_code_security_configurations(
        self, current_organization: GitHubOrganization, plan: CodeSecurityConfigurationPlan
    ) -> None:
        """
        Sets what the costs of the code security configurations depend on: the plan of the organization, and whether
        private repositories are attached to them once the patches are applied, None if not known.
        """
        attached_to_private_repositories, unknown_attachments = self._get_attachments_of_private_repositories(
            current_organization, plan
        )
        # a private repository whose attachment is not known might be attached to any existing configuration
        existing_configurations = {x.name for x in current_organization.code_security_configurations}

        for configuration in self.code_security_configurations:
            configuration.organization_plan = self.settings.plan
            if configuration.name in attached_to_private_repositories:
                configuration.attached_to_private_repositories = True
            elif unknown_attachments and configuration.name in existing_configurations:
                configuration.attached_to_private_repositories = None
            else:
                configuration.attached_to_private_repositories = False

    def _get_attachments_of_private_repositories(
        self, current_organization: GitHubOrganization, plan: CodeSecurityConfigurationPlan
    ) -> tuple[set[str], bool]:
        """
        Returns the configurations attached to private repositories once the patches are applied, the one they
        specify, otherwise the one currently attached to them, and whether the attachment of some private
        repositories is not known, as attachments are not retrieved from GitHub, e.g. for an organization loaded
        from a file, and they do not specify a configuration.
        """
        attachments_known = current_organization.attached_code_security_configurations is not None
        attached_configurations: set[str] = set()
        unknown_attachments = False

        for repo in filter(lambda x: x.private is True, self.repositories):
            if is_set_and_present(repo.code_security_configuration):
                attached_configurations.add(repo.code_security_configuration)
            elif not attachments_known:
                unknown_attachments = True
            else:
                # a renamed repository is still known by its former name
                for name in repo.get_all_names():
                    configuration = plan.get_planned_attached_configuration(name)
                    if configuration is not None:
                        attached_configurations.add(configuration.name)

        return attached_configurations, unknown_attachments

    def get_attached_code_security_configuration(
        self, repo: Repository
    ) -> OrganizationCodeSecurityConfiguration | None:
        """Returns the code security configuration that a repository references, if it is defined."""
        name = repo.code_security_configuration
        return self.get_code_security_configuration(name) if is_set_and_present(name) else None

    def get_effective_repository(self, repo: Repository) -> Repository:
        """
        Returns the repository with the security settings that the code security configuration it references sets,
        as they take precedence over the ones of the repository. A repository that does not reference a
        configuration keeps its own settings, the configuration attached to it on GitHub being unknown.
        """
        configuration = self.get_attached_code_security_configuration(repo)
        if configuration is None:
            return repo

        effective_repo = copy.copy(repo)
        for key, value in configuration.get_repository_settings(repo.private is True).items():
            setattr(effective_repo, key, value)

        return effective_repo

    def add_repository(self, repo: Repository) -> None:
        self.repositories.append(repo)

    def get_repository(self, repo_name: str) -> Repository | None:
        return next(filter(lambda x: x.name == repo_name, self.repositories), None)  # type: ignore

    def get_repository_by_name_or_alias(self, repo_name: str) -> Repository | None:
        # also match the aliases of renamed repositories, like live patches do
        return next(filter(lambda x: repo_name in x.get_all_names(), self.repositories), None)  # type: ignore

    def set_repositories(self, repos: list[Repository]) -> None:
        self.repositories = repos

    def _validate_default_code_security_configurations(self, context: ValidationContext) -> None:
        default_configurations = [x for x in self.code_security_configurations if x.is_default_for_new_repos()]

        if len(default_configurations) > 0 and self.settings.default_code_security_configurations_disabled is True:
            context.add_failure(
                FailureType.ERROR,
                f"{default_configurations[0].get_model_header()} is set as default for new repositories, while "
                f"setting 'default_code_security_configurations_disabled' of the organization removes any default "
                f"code security configuration, set it to 'false' to use a default code security configuration.",
            )

        # a configuration can be the default for a visibility of new repositories at most once
        defaults_by_visibility: dict[str, str] = {}
        for configuration in default_configurations:
            for visibility in configuration.get_default_visibilities():
                existing_default = defaults_by_visibility.get(visibility)
                if existing_default is not None:
                    context.add_failure(
                        FailureType.ERROR,
                        f"{configuration.get_model_header()} is set as default for new '{visibility}' repositories, "
                        f"while code security configuration '{existing_default}' is already the default for them.",
                    )
                else:
                    defaults_by_visibility[visibility] = configuration.name

    def _validate_repository_names(self, context: ValidationContext) -> None:
        """
        Reports a name or alias of a repository that another repository also uses, in any case: repository names are
        case-insensitive on GitHub, so both would designate the same repository. Two names are an error, as GitHub
        cannot hold both repositories, and so is an alias that is exactly another name or alias, which otterdog cannot
        match to live repositories. An alias that differs in case is a warning, as it can record a former name that
        another repository uses now.
        """
        # every use of each name in lower case: the repository, the name as written, whether it is its name
        uses_by_name: dict[str, list[tuple[Repository, str, bool]]] = {}
        for repo in self.repositories:
            for index, name in enumerate(repo.get_all_names()):
                uses_by_name.setdefault(name.lower(), []).append((repo, name, index == 0))

        for uses in uses_by_name.values():
            named = [use for use in uses if use[2]]
            for repo, name, _ in named[1:]:
                context.add_failure(
                    FailureType.ERROR,
                    f"{repo.get_model_header()} has the name '{name}', as does repository '{named[0][1]}', while "
                    f"repository names are case-insensitive on GitHub: both designate the same repository.",
                )

            for repo, alias, is_name in uses:
                # a repository renamed to another case of its name keeps its former name as an alias
                others = [use for use in uses if use[0] is not repo]
                if is_name or len(others) == 0:
                    continue

                # the same name in the same case first, which `plan` cannot match, then a name rather than an alias
                exact = [use for use in others if use[1] == alias]
                other_repo, other_name, other_is_name = max(exact or others, key=lambda use: use[2])
                if other_is_name:
                    other = f"repository '{other_name}'"
                else:
                    other = f"the alias '{other_name}' of repository '{other_repo.name}'"
                if len(exact) > 0:
                    context.add_failure(
                        FailureType.ERROR,
                        f"{repo.get_model_header()} has the alias '{alias}', which is also {other}: remove the alias "
                        f"if it records a former name.",
                    )
                else:
                    context.add_failure(
                        FailureType.WARNING,
                        f"{repo.get_model_header()} has the alias '{alias}', which designates the same repository as "
                        f"{other}, as repository names are case-insensitive on GitHub: remove the alias if it records "
                        f"a former name.",
                    )

    async def validate(
        self,
        config: OtterdogConfig,
        jsonnet_config: JsonnetConfig,
        secret_resolver: SecretResolver,
        provider: GitHubProvider | None,
        secret_access_policy: SecretAccessPolicy | None = None,
    ) -> ValidationContext:
        """
        Validates the organization. Without provider, e.g. in the playground of the dashboard, the validations
        depending on the current state of the organization on GitHub are skipped: the members of its teams being
        members of the organization, and the languages of code scanning being detected in its repositories.
        """

        # only retrieve the list of current organization members if there are teams defined
        org_members: set[str] | None
        if provider is None:
            org_members = None
        elif len(self.teams) > 0:
            org_members = {x["login"] for x in await provider.rest_api.org.list_members(self.github_id)}
        else:
            org_members = set()

        default_org = GitHubOrganization.from_model_data(
            jsonnet_config.default_org_config_for_org_id(self.project_name, self.github_id)
        )

        context = ValidationContext(
            self,
            secret_resolver,
            jsonnet_config.template_dir,
            org_members,
            {t.name for t in default_org.teams},
            config.exclude_teams_pattern,
            provider=provider,
            secret_access_policy=secret_access_policy,
        )
        self.settings.validate(context, self)

        enterprise_plan = self.settings.plan == "enterprise"

        if len(self.roles) > 0 and not enterprise_plan:
            context.add_failure(
                FailureType.ERROR,
                f"use of organization roles requires an 'enterprise' plan, while this organization is "
                f"currently on a '{self.settings.plan}' plan.",
            )
        else:
            for role in self.roles:
                role.validate(context, self)

        for team in self.teams:
            team.validate(context, self)

        for webhook in self.webhooks:
            webhook.validate(context, self)

        for secret in self.secrets:
            secret.validate(context, self)

        for dependabot_secret in self.dependabot_secrets:
            dependabot_secret.validate(context, self)

        for codespaces_secret in self.codespaces_secrets:
            codespaces_secret.validate(context, self)

        if len(self.rulesets) > 0 and not enterprise_plan:
            context.add_failure(
                FailureType.ERROR,
                f"use of organization rulesets requires an 'enterprise' plan, while this organization is "
                f"currently on a '{self.settings.plan}' plan.",
            )
        else:
            for ruleset in self.rulesets:
                ruleset.validate(context, self)

        for configuration in self.code_security_configurations:
            configuration.validate(context, self)

        self._validate_default_code_security_configurations(context)

        for policy in self.actions_policies:
            policy.validate(context, self)

        self._validate_repository_names(context)

        # Run synchronous validations and collect repos needing API code scanning validation
        repos_needing_codescaning_language_validation = []
        for repo in self.repositories:
            repo.validate(context, self)
            if repo.requires_language_validation():
                repos_needing_codescaning_language_validation.append(repo)

        if repos_needing_codescaning_language_validation and context.provider is not None:
            existing_repositories: set[str] | None
            try:
                # repository names are case-insensitive on GitHub
                existing_repositories = {name.lower() for name in await context.provider.get_repos(self.github_id)}
            except Exception as e:
                context.add_failure(
                    FailureType.WARNING,
                    f"could not retrieve repositories to validate code scanning languages: {e}",
                )
                existing_repositories = None

            if existing_repositories is not None:
                repos_to_validate = []
                for repo in repos_needing_codescaning_language_validation:
                    # take aliases into account, a renamed repository still exists under its previous name
                    if not any(name.lower() in existing_repositories for name in repo.get_all_names()):
                        context.add_failure(
                            FailureType.ERROR,
                            f"{repo.get_model_header()} has 'code_scanning_default_languages' configured "
                            "while the repository does not yet exist.",
                        )
                    else:
                        repos_to_validate.append(repo)

                tasks = [repo.validate_code_scanning_languages(context, self) for repo in repos_to_validate]
                await asyncio.gather(*tasks)

        return context

    @staticmethod
    def _validate_org_config(data: dict[str, Any]) -> list[tuple[str, str]]:
        """
        Validates the data with the json schema, returns the unknown properties, which are ignored, as the path of the
        object having them and their name, e.g. ('repositories[name="my-repo"]', 'has_wikki').
        """

        from jsonschema import Draft202012Validator
        from jsonschema.exceptions import best_match
        from referencing import Registry, Resource
        from referencing.exceptions import NoSuchResource

        with as_file(files(resources).joinpath("schemas")) as resource_dir:

            def retrieve_from_filesystem(uri: str):
                path = resource_dir.joinpath(uri)
                if not path.exists():
                    raise NoSuchResource(ref=uri)  # type: ignore

                contents = json.loads(path.read_text())
                return Resource.from_contents(contents)

            registry = Registry(retrieve=retrieve_from_filesystem)  # type: ignore
            validator = Draft202012Validator(_ORG_SCHEMA, registry=registry)

            blocking_errors = []
            unknown_properties: list[tuple[str, str]] = []
            for error in validator.iter_errors(data):
                if error.validator == "additionalProperties":
                    _logger.warning(
                        "ignoring unknown properties found while validating organization config: %s",
                        error.message,
                    )
                    path = GitHubOrganization._format_config_path(data, error.absolute_path)
                    unknown_properties.extend((path, name) for name in _additional_properties(error))
                else:
                    blocking_errors.append(error)

            if blocking_errors:
                # an error of an 'anyOf' schema only states that no alternative matched,
                # report the most relevant error of its alternatives instead.
                messages = []
                for error in blocking_errors:
                    cause = best_match([error])
                    path = GitHubOrganization._format_config_path(data, cause.absolute_path)
                    messages.append(f"invalid value at '{path}': {cause.message}")

                raise RuntimeError("\n".join(messages)) from blocking_errors[0]

            return unknown_properties

    @staticmethod
    def _format_config_path(data: Any, path: Iterable[str | int]) -> str:
        """
        Formats the path of a value in the configuration, identifying list items by their name if available,
        e.g. 'repositories[name="my-repo"].rulesets[name="main"].required_pull_request'.
        """
        result = ""
        for element in path:
            if isinstance(element, int):
                data = data[element]
                if isinstance(data, dict) and "name" in data:
                    result += f'[name="{data["name"]}"]'
                else:
                    result += f"[{element}]"
            else:
                data = data[element]
                result += f".{element}" if result else element

        return result

    def get_model_objects(self) -> Iterator[tuple[ModelObject, ModelObject | None]]:
        yield self.settings, None
        yield from self.settings.get_model_objects()

        for role in self.roles:
            yield role, None
            yield from role.get_model_objects()

        for team in self.teams:
            yield team, None
            yield from team.get_model_objects()

        for webhook in self.webhooks:
            yield webhook, None
            yield from webhook.get_model_objects()

        for secret in self.secrets:
            yield secret, None
            yield from secret.get_model_objects()

        for dependabot_secret in self.dependabot_secrets:
            yield dependabot_secret, None
            yield from dependabot_secret.get_model_objects()

        for codespaces_secret in self.codespaces_secrets:
            yield codespaces_secret, None
            yield from codespaces_secret.get_model_objects()

        for variable in self.variables:
            yield variable, None
            yield from variable.get_model_objects()

        for ruleset in self.rulesets:
            yield ruleset, None
            yield from ruleset.get_model_objects()

        for configuration in self.code_security_configurations:
            yield configuration, None
            yield from configuration.get_model_objects()

        for policy in self.actions_policies:
            yield policy, None
            yield from policy.get_model_objects()

        for repo in self.repositories:
            yield repo, None
            yield from repo.get_model_objects()

    @classmethod
    def from_model_data(cls, data: dict[str, Any]) -> GitHubOrganization:
        return cls.from_model_data_with_unknown_properties(data)[0]

    @classmethod
    def from_model_data_with_unknown_properties(
        cls, data: dict[str, Any]
    ) -> tuple[GitHubOrganization, list[tuple[str, str]]]:
        """
        Returns the organization of the data, and the unknown properties of the data, which are ignored, see
        _validate_org_config.
        """

        # validate the input data with the json schema.
        unknown_properties = cls._validate_org_config(data)

        mapping = {
            "project_name": S("project_name"),
            "github_id": S("github_id"),
            "settings": S("settings") >> F(lambda x: OrganizationSettings.from_model_data(x)),
            "roles": OptionalS("roles", default=[]) >> Forall(lambda x: OrganizationRole.from_model_data(x)),
            "teams": OptionalS("teams", default=[]) >> Forall(lambda x: Team.from_model_data(x)),
            "webhooks": OptionalS("webhooks", default=[]) >> Forall(lambda x: OrganizationWebhook.from_model_data(x)),
            "secrets": OptionalS("secrets", default=[]) >> Forall(lambda x: OrganizationSecret.from_model_data(x)),
            "dependabot_secrets": OptionalS("dependabot_secrets", default=[])
            >> Forall(lambda x: OrganizationDependabotSecret.from_model_data(x)),
            "codespaces_secrets": OptionalS("codespaces_secrets", default=[])
            >> Forall(lambda x: OrganizationCodespacesSecret.from_model_data(x)),
            "variables": OptionalS("variables", default=[])
            >> Forall(lambda x: OrganizationVariable.from_model_data(x)),
            "rulesets": OptionalS("rulesets", default=[]) >> Forall(lambda x: OrganizationRuleset.from_model_data(x)),
            "code_security_configurations": OptionalS("code_security_configurations", default=[])
            >> Forall(lambda x: OrganizationCodeSecurityConfiguration.from_model_data(x)),
            "actions_policies": OptionalS("actions_policies", default=[])
            >> Forall(lambda x: OrganizationActionsPolicy.from_model_data(x)),
            "repositories": OptionalS("repositories", default=[]) >> Forall(lambda x: Repository.from_model_data(x)),
        }

        org = cls(**bend(mapping, data))
        org.repositories = [x.coerce_from_org_settings(org.settings) for x in org.repositories]
        return org, unknown_properties

    def resolve_secrets(self, secret_resolver: Callable[[str], str]) -> None:
        for webhook in self.webhooks:
            webhook.resolve_secrets(secret_resolver)

        for secret in self.secrets:
            secret.resolve_secrets(secret_resolver)

        for dependabot_secret in self.dependabot_secrets:
            dependabot_secret.resolve_secrets(secret_resolver)

        for codespaces_secret in self.codespaces_secrets:
            codespaces_secret.resolve_secrets(secret_resolver)

        for repo in self.repositories:
            repo.resolve_secrets(secret_resolver)

        self._secrets_resolved = True

    def copy_secrets(self, other_org: GitHubOrganization) -> None:
        for webhook in self.webhooks:
            other_webhook = other_org.get_webhook(webhook.url)
            if other_webhook is not None:
                webhook.copy_secrets(other_webhook)

        for secret in self.secrets:
            other_secret = other_org.get_secret(secret.name)
            if other_secret is not None:
                secret.copy_secrets(other_secret)

        for dependabot_secret in self.dependabot_secrets:
            other_dependabot_secret = other_org.get_dependabot_secret(dependabot_secret.name)
            if other_dependabot_secret is not None:
                dependabot_secret.copy_secrets(other_dependabot_secret)

        for codespaces_secret in self.codespaces_secrets:
            other_codespaces_secret = other_org.get_codespaces_secret(codespaces_secret.name)
            if other_codespaces_secret is not None:
                codespaces_secret.copy_secrets(other_codespaces_secret)

        for repo in self.repositories:
            other_repo = other_org.get_repository(repo.name)
            if other_repo is not None:
                repo.copy_secrets(other_repo)

    def update_dummy_secrets(self, new_value: str) -> None:
        for model_object, _ in self.get_model_objects():
            model_object.update_dummy_secrets(new_value)

    def unset_settings_requiring_web_ui(self) -> None:
        for model_object, _ in self.get_model_objects():
            model_object.unset_settings_requiring_web_ui()

    def to_jsonnet(self, config: JsonnetConfig, context: PatchContext) -> str:
        default_org = GitHubOrganization.from_model_data(
            config.default_org_config_for_org_id(self.project_name, self.github_id)
        )

        output = StringIO()
        printer = IndentingPrinter(output)

        printer.println(f"local orgs = {config.import_statement};")
        printer.println()
        printer.println(f"orgs.{config.create_org}('{self.project_name}', '{self.github_id}') {{")
        printer.level_up()

        # print organization settings
        printer.print("settings+:")
        self.settings.to_jsonnet(printer, config, context, False, default_org.settings)

        # print organization roles
        if len(self.roles) > 0:
            default_org_role = OrganizationRole.from_model_data(config.default_org_role_config)

            printer.println("roles+: [")
            printer.level_up()

            for role in self.roles:
                role.to_jsonnet(printer, config, context, False, default_org_role)

            printer.level_down()
            printer.println("],")

        # print teams
        if len(self.teams) > 0:
            teams_by_name = associate_by_key(self.teams, lambda x: x.name)
            default_teams_by_name = associate_by_key(default_org.teams, lambda x: x.name)

            # remove teams inherited from the default config
            for default_team_name in set(default_teams_by_name):
                if default_team_name in teams_by_name:
                    teams_by_name.pop(default_team_name)

            if len(teams_by_name) > 0:
                default_team = Team.from_model_data(config.default_team_config)

                printer.println("teams+: [")
                printer.level_up()

                for _, team in sorted(teams_by_name.items()):
                    team.to_jsonnet(printer, config, context, False, default_team)

                printer.level_down()
                printer.println("],")

        # print organization webhooks
        if len(self.webhooks) > 0:
            default_org_webhook = OrganizationWebhook.from_model_data(config.default_org_webhook_config)

            printer.println("webhooks+: [")
            printer.level_up()

            for webhook in self.webhooks:
                webhook.to_jsonnet(printer, config, context, False, default_org_webhook)

            printer.level_down()
            printer.println("],")

        # print organization secrets
        if len(self.secrets) > 0:
            default_org_secret = OrganizationSecret.from_model_data(config.default_org_secret_config)

            printer.println("secrets+: [")
            printer.level_up()

            for secret in self.secrets:
                secret.to_jsonnet(printer, config, context, False, default_org_secret)

            printer.level_down()
            printer.println("],")

        if len(self.dependabot_secrets) > 0:
            default_dependabot_secret = OrganizationDependabotSecret.from_model_data(
                config.default_org_dependabot_secret_config
            )

            printer.println("dependabot_secrets+: [")
            printer.level_up()

            for dependabot_secret in self.dependabot_secrets:
                dependabot_secret.to_jsonnet(printer, config, context, False, default_dependabot_secret)

            printer.level_down()
            printer.println("],")

        if len(self.codespaces_secrets) > 0:
            default_codespaces_secret = OrganizationCodespacesSecret.from_model_data(
                config.default_org_codespaces_secret_config
            )

            printer.println("codespaces_secrets+: [")
            printer.level_up()

            for codespaces_secret in self.codespaces_secrets:
                codespaces_secret.to_jsonnet(printer, config, context, False, default_codespaces_secret)

            printer.level_down()
            printer.println("],")

        # print organization variables
        if len(self.variables) > 0:
            default_org_variable = OrganizationVariable.from_model_data(config.default_org_variable_config)

            printer.println("variables+: [")
            printer.level_up()

            for variable in self.variables:
                variable.to_jsonnet(printer, config, context, False, default_org_variable)

            printer.level_down()
            printer.println("],")

        # print organization rulesets
        if len(self.rulesets) > 0:
            default_org_ruleset = OrganizationRuleset.from_model_data(config.default_org_ruleset_config)

            printer.println("rulesets+: [")
            printer.level_up()

            for ruleset in self.rulesets:
                ruleset.to_jsonnet(printer, config, context, False, default_org_ruleset)

            printer.level_down()
            printer.println("],")

        # print organization code security configurations
        if len(self.code_security_configurations) > 0:
            default_configuration = OrganizationCodeSecurityConfiguration.from_model_data(
                config.default_org_code_security_configuration_config
            )

            printer.println("code_security_configurations+: [")
            printer.level_up()

            for configuration in self.code_security_configurations:
                configuration.to_jsonnet(printer, config, context, False, default_configuration)

            printer.level_down()
            printer.println("],")

        # print organization actions policies
        if len(self.actions_policies) > 0:
            default_actions_policy = OrganizationActionsPolicy.from_model_data(config.default_org_actions_policy_config)

            printer.println("actions_policies+: [")
            printer.level_up()

            for policy in self.actions_policies:
                policy.to_jsonnet(printer, config, context, False, default_actions_policy)

            printer.level_down()
            printer.println("],")

        # print repositories
        if len(self.repositories) > 0:
            repos_by_name = associate_by_key(self.repositories, lambda x: x.name)
            default_repos_by_name = associate_by_key(default_org.repositories, lambda x: x.name)

            # add all default repos which are not yet contained in repos
            for default_repo_name, default_repo in default_repos_by_name.items():
                if repos_by_name.get(default_repo_name) is None:
                    repos_by_name[default_repo_name] = default_repo

            default_org_repo = Repository.from_model_data(config.default_repo_config)

            printer.println("_repositories+:: [")
            printer.level_up()

            for repo_name, repo in sorted(repos_by_name.items()):
                if repo_name in default_repos_by_name:
                    other_repo = default_repos_by_name[repo_name]
                    extend = True
                else:
                    other_repo = default_org_repo
                    extend = False

                repo.to_jsonnet(printer, config, context, extend, other_repo)

            printer.level_down()
            printer.println("],")

        printer.level_down()
        printer.println("}")

        return output.getvalue()

    def generate_live_patch(
        self, current_organization: GitHubOrganization, context: LivePatchContext, handler: LivePatchHandler
    ) -> None:
        OrganizationRole.generate_live_patch_of_list(self.roles, current_organization.roles, None, context, handler)
        Team.generate_live_patch_of_list(self.teams, current_organization.teams, None, context, handler)
        OrganizationSettings.generate_live_patch(
            self._settings_with_normalized_repository_names(current_organization.settings),
            current_organization.settings,
            None,
            context,
            handler,
        )
        OrganizationWebhook.generate_live_patch_of_list(
            self.webhooks, current_organization.webhooks, None, context, handler
        )
        OrganizationSecret.generate_live_patch_of_list(
            self.secrets, current_organization.secrets, None, context, handler
        )
        OrganizationDependabotSecret.generate_live_patch_of_list(
            self.dependabot_secrets, current_organization.dependabot_secrets, None, context, handler
        )
        OrganizationCodespacesSecret.generate_live_patch_of_list(
            self.codespaces_secrets, current_organization.codespaces_secrets, None, context, handler
        )
        OrganizationVariable.generate_live_patch_of_list(
            self.variables, current_organization.variables, None, context, handler
        )

        # organization rulesets are applied before the repositories, e.g. to lift the protection of a repository name
        # before renaming it, except the required workflows of a repository created by this apply; the current
        # repositories are only the ones of the repository filter, as are the repositories this apply creates
        current_repository_names = {repo.name.lower(): repo.name for repo in current_organization.repositories}
        new_repositories = {
            f"{self.github_id}/{repo.name}".lower()
            for repo in self.repositories
            if repo.include_for_live_patch(context)
            and not any(name.lower() in current_repository_names for name in repo.get_all_names())
        }
        deferred_ruleset_patches: list[LivePatch] = []

        def handle_ruleset_patch(patch: LivePatch) -> None:
            ruleset = patch.expected_object
            if (
                isinstance(ruleset, OrganizationRuleset)
                and is_set_and_present(ruleset.required_workflows)
                and not ruleset.required_workflows.get_repositories().isdisjoint(new_repositories)
            ):
                if (deferred_patch := self._apply_ruleset_changes_before_workflows(patch, handler)) is not None:
                    deferred_ruleset_patches.append(deferred_patch)
            else:
                handler(patch)

        OrganizationRuleset.generate_live_patch_of_list(
            self._rulesets_with_current_workflow_repositories(current_repository_names),
            current_organization.rulesets,
            None,
            context,
            handle_ruleset_patch,
        )
        context.code_security_configuration_plan = self.plan_code_security_configurations(
            current_organization, context.deletes
        )
        self._set_costs_of_code_security_configurations(current_organization, context.code_security_configuration_plan)
        OrganizationCodeSecurityConfiguration.generate_live_patch_of_list(
            self.code_security_configurations,
            current_organization.code_security_configurations,
            None,
            context,
            handler,
        )
        OrganizationActionsPolicy.generate_live_patch_of_list(
            self.actions_policies, current_organization.actions_policies, None, context, handler
        )
        Repository.generate_live_patch_of_list(
            self.repositories, current_organization.repositories, None, context, handler
        )

        for patch in deferred_ruleset_patches:
            handler(patch)

    @staticmethod
    def _apply_ruleset_changes_before_workflows(patch: LivePatch, handler: LivePatchHandler) -> LivePatch | None:
        """
        Handles the patch of an organization ruleset requiring a workflow of a repository created by the apply, and
        returns the patch applied after the repositories, if any. A new ruleset only adds protections, it is created
        after the repositories. The changes of an existing ruleset are applied before the repositories with the
        current workflows and their expected settings, e.g. to lift the protection of a repository name before
        renaming it, or to allow the creation of a repository that the current workflows would block, and its
        workflows after the repositories.
        """
        changes = patch.changes or {}
        if patch.patch_type != LivePatchType.CHANGE:
            return patch

        if "required_workflows" not in changes:
            # the current workflows only require existing repositories
            handler(patch)
            return None

        expected_ruleset = cast("OrganizationRuleset", patch.expected_object)
        current_ruleset = cast("OrganizationRuleset", patch.current_object)
        workflows_before, workflows_change = GitHubOrganization._current_workflows_with_expected_settings(
            expected_ruleset, current_ruleset
        )

        changes_before = {key: change for key, change in changes.items() if key != "required_workflows"}
        if workflows_change is not None:
            changes_before["required_workflows"] = workflows_change

        if len(changes_before) == 0:
            return patch

        def patch_of(ruleset: OrganizationRuleset, ruleset_changes: dict[str, Change]) -> LivePatch:
            return LivePatch.of_changes(
                ruleset,
                current_ruleset,
                ruleset_changes,
                patch.parent_object,
                patch.forced_update,
                patch.fn,
                patch.changes_object_to_readonly,
            )

        ruleset_before = copy.copy(expected_ruleset)
        ruleset_before.required_workflows = workflows_before
        handler(patch_of(ruleset_before, changes_before))

        return patch_of(expected_ruleset, {"required_workflows": changes["required_workflows"]})

    @staticmethod
    def _current_workflows_with_expected_settings(
        expected_ruleset: OrganizationRuleset, current_ruleset: OrganizationRuleset
    ) -> tuple[WorkflowsSettings | None, Change | None]:
        """
        The current required workflows of a ruleset with their expected settings, and their change if any.
        """
        current_workflows = current_ruleset.required_workflows
        expected_workflows = expected_ruleset.required_workflows
        if not is_set_and_present(current_workflows) or not is_set_and_present(expected_workflows):
            return current_workflows, None

        workflows = copy.copy(current_workflows)
        workflows.do_not_enforce_on_create = expected_workflows.do_not_enforce_on_create
        return workflows, workflows.get_difference_from(current_workflows)

    def _rulesets_with_current_workflow_repositories(
        self, current_repository_names: dict[str, str]
    ) -> list[OrganizationRuleset]:
        # GitHub references the repository of a required workflow by its id: a workflow of a repository renamed by
        # the same apply references it by its current name, which can be resolved before the rename and is no change
        current_full_names: dict[str, str] = {}
        for repo in self.repositories:
            if repo.name.lower() in current_repository_names:
                continue

            for alias in repo.aliases:
                if (current_name := current_repository_names.get(alias.lower())) is not None:
                    current_full_names[f"{self.github_id}/{repo.name}".lower()] = f"{self.github_id}/{current_name}"
                    break

        if len(current_full_names) == 0:
            return self.rulesets

        return [
            dataclasses.replace(
                ruleset, required_workflows=ruleset.required_workflows.with_renamed_repositories(current_full_names)
            )
            if is_set_and_present(ruleset.required_workflows)
            else ruleset
            for ruleset in self.rulesets
        ]

    def _settings_with_normalized_repository_names(
        self, current_settings: OrganizationSettings
    ) -> OrganizationSettings:
        expected_names = self.settings.immutable_releases_selected_repositories
        current_names = current_settings.immutable_releases_selected_repositories
        if not is_set_and_valid(expected_names) or not is_set_and_valid(current_names):
            return self.settings

        # repository names are case-insensitive on GitHub, and a renamed repository is still known under its aliases:
        # use the name retrieved from GitHub for any configured name designating the same repository, and keep
        # each repository only once as GitHub does.
        names_by_alias = {name.lower(): repo.name for repo in self.repositories for name in repo.get_all_names()}

        def resolve(name: str) -> str:
            return names_by_alias.get(name.lower(), name).lower()

        current_names_by_repo = {resolve(name): name for name in current_names}

        selected_names_by_repo: dict[str, str] = {}
        for name in expected_names:
            selected_names_by_repo.setdefault(resolve(name), current_names_by_repo.get(resolve(name), name))

        settings = copy.copy(self.settings)
        settings.immutable_releases_selected_repositories = list(selected_names_by_repo.values())
        return settings

    @classmethod
    def load_from_file(cls, github_id: str, config_file: str) -> GitHubOrganization:
        if not os.path.exists(config_file):
            msg = f"configuration file '{config_file}' for organization '{github_id}' does not exist"
            raise RuntimeError(msg)

        _logger.debug("loading configuration for organization '%s' from file '%s'", github_id, config_file)
        data = jsonnet_evaluate_file(config_file)

        return cls.from_model_data(data)

    @classmethod
    async def load_from_provider(
        cls,
        project_name: str,
        github_id: str,
        jsonnet_config: JsonnetConfig,
        provider: GitHubProvider,
        no_web_ui: bool = False,
        repo_filter: str | None = None,
        exclude_teams: ExclusionPatterns | None = None,
        expected_org: GitHubOrganization | None = None,
        exclude_environments: ExclusionPatterns | None = None,
    ) -> GitHubOrganization:
        import asyncer

        app_installations = {
            str(installation["app_id"]): installation["app_slug"]
            for installation in await provider.rest_api.org.get_app_installations(github_id)
        }

        @debug_times("settings")
        async def _load_settings() -> OrganizationSettings:
            # FIXME: this uses the keys from the model schema which might be different to the provider schema
            #        for now this is the same for organization settings, but there might be cases where it is different.
            default_settings = jsonnet_config.default_org_config["settings"]
            included_keys = set(default_settings.keys())
            # only the workflow settings defined by the default config, or configured explicitly, are retrieved
            default_workflows = default_settings.get("workflows") or {}
            workflow_included_keys = {k for k, v in default_workflows.items() if v is not None}
            if expected_org is not None:
                workflow_included_keys.update(_configured_keys(expected_org.settings.workflows))
            github_settings = await provider.get_org_settings(github_id, included_keys, no_web_ui)

            # for import (no expected config) always fetch workflow settings, even if the
            # default template doesn't define a "workflows" section
            if "workflows" in included_keys or expected_org is None:
                github_settings["workflows"] = await provider.get_org_workflow_settings(
                    github_id, included_keys=workflow_included_keys
                )

            settings = OrganizationSettings.from_provider_data(github_id, github_settings)

            if "custom_properties" in included_keys:
                github_custom_properties = await provider.get_org_custom_properties(github_id)
                settings.custom_properties = [
                    CustomProperty.from_provider_data(github_id, x) for x in github_custom_properties
                ]

            return settings

        org_settings = await _load_settings()
        org = cls(project_name, github_id, org_settings, _loaded_from_github=True)

        @debug_times("roles")
        async def _load_roles() -> None:
            if jsonnet_config.default_org_role_config is not None and org.settings.plan == "enterprise":
                github_roles = await provider.get_org_custom_roles(github_id)
                for role in github_roles:
                    org.add_role(OrganizationRole.from_provider_data(github_id, role))
            else:
                _logger.debug("not reading org webhooks, no default config available")

        @debug_times("teams")
        async def _load_teams() -> None:
            if jsonnet_config.default_team_config is not None:
                default_org = GitHubOrganization.from_model_data(
                    jsonnet_config.default_org_config_for_org_id(project_name, github_id)
                )

                idp_group_loader = _TeamIdentityProviderGroupLoader(provider, github_id, jsonnet_config)

                github_teams = await provider.get_org_teams(github_id)
                for team in github_teams:
                    team_name = team["name"]
                    team_slug = team["slug"]

                    default_org.get_team(team_name)
                    if (
                        exclude_teams is not None
                        and exclude_teams.match(team_slug)
                        and default_org.get_team(team_name) is None
                    ):
                        continue
                    team_members = await provider.get_org_team_members(github_id, team_slug)
                    team["members"] = team_members

                    await idp_group_loader.add_external_groups(team_slug, team)

                    team_model = Team.from_provider_data(github_id, team)
                    for team_sync in await idp_group_loader.get_team_sync_groups(team_slug):
                        team_model.add_team_sync(team_sync)

                    org.add_team(team_model)
            else:
                _logger.debug("not reading teams, no default config available")

        @debug_times("webhooks")
        async def _load_webhooks() -> None:
            if jsonnet_config.default_org_webhook_config is not None:
                github_webhooks = await provider.get_org_webhooks(github_id)
                for webhook in github_webhooks:
                    org.add_webhook(OrganizationWebhook.from_provider_data(github_id, webhook))
            else:
                _logger.debug("not reading org webhooks, no default config available")

        @debug_times("secrets")
        async def _load_secrets() -> None:
            if jsonnet_config.default_org_secret_config is not None:
                github_secrets = await provider.get_org_secrets(github_id)
                for secret in github_secrets:
                    org.add_secret(OrganizationSecret.from_provider_data(github_id, secret))
            else:
                _logger.debug("not reading org secrets, no default config available")

        @debug_times("dependabot_secrets")
        async def _load_dependabot_secrets() -> None:
            if jsonnet_config.default_org_dependabot_secret_config is not None:
                github_secrets = await provider.get_org_dependabot_secrets(github_id)
                for secret in github_secrets:
                    org.add_dependabot_secret(OrganizationDependabotSecret.from_provider_data(github_id, secret))
            else:
                _logger.debug("not reading org Dependabot secrets, no default config available")

        @debug_times("codespaces_secrets")
        async def _load_codespaces_secrets() -> None:
            if jsonnet_config.default_org_codespaces_secret_config is not None:
                try:
                    github_secrets = await provider.get_org_codespaces_secrets(github_id)
                except SecretsNotAvailableError as ex:
                    _skip_unavailable_secrets(ex, github_id, expected_org.codespaces_secrets if expected_org else None)
                    return

                for secret in github_secrets:
                    org.add_codespaces_secret(OrganizationCodespacesSecret.from_provider_data(github_id, secret))
            else:
                _logger.debug("not reading org Codespaces secrets, no default config available")

        @debug_times("variables")
        async def _load_variables() -> None:
            if jsonnet_config.default_org_variable_config is not None:
                github_variables = await provider.get_org_variables(github_id)
                for variable in github_variables:
                    org.add_variable(OrganizationVariable.from_provider_data(github_id, variable))
            else:
                _logger.debug("not reading org secrets, no default config available")

        @debug_times("rulesets")
        async def _load_rulesets() -> None:
            if jsonnet_config.default_org_ruleset_config is not None:
                _logger.debug("loading org rulesets for org '%s' (plan=%s)", github_id, org.settings.plan)
                github_rulesets = await provider.get_org_rulesets(github_id)
                await _enrich_user_bypass_actors(github_rulesets, provider)
                await _enrich_workflow_repositories(github_rulesets, provider)
                for ruleset in github_rulesets:
                    r = OrganizationRuleset.from_provider_data(github_id, ruleset)

                    # FIXME: this is a hack to resolve integration_id to an app_slug for OrgRulesets.
                    #        Unfortunately, the GH Api decides to not include an app_slug for status_checks of
                    #        OrgRulesets (it is present for RepoRulesets), so we fix that after retrieving
                    #        the ruleset data. Instead of fixing the dict data, we should pass some additional
                    #        data to the `from_provider_data` function to make that generic.
                    if r.required_status_checks is not None:
                        for i, check in enumerate(r.required_status_checks.status_checks):
                            if ":" in check:
                                app, check_name = re.split(":", check, maxsplit=1)
                                if app in app_installations:
                                    r.required_status_checks.status_checks[i] = f"{app_installations[app]}:{check_name}"

                    org.add_ruleset(r)
            else:
                _logger.debug("not reading org secrets, no default config available")

        @debug_times("actions_policies")
        async def _load_actions_policies() -> None:
            if jsonnet_config.default_org_actions_policy_config is not None:
                github_policies = await provider.get_org_actions_policies(github_id)
                await _enrich_actions_policy_actors(github_policies, github_id, provider, app_installations)
                for policy in github_policies:
                    org.add_actions_policy(OrganizationActionsPolicy.from_provider_data(github_id, policy))
            else:
                _logger.debug("not reading org actions policies, no default config available")

        @debug_times("code_security_configurations")
        async def _load_code_security_configurations() -> None:
            if jsonnet_config.default_org_code_security_configuration_config is not None:
                github_configurations = await provider.get_org_code_security_configurations(github_id)
                await _enrich_team_bypass_reviewers(github_configurations, github_id, provider)
                _add_code_security_configurations(org, github_id, github_configurations)
            else:
                _logger.debug("not reading org code security configurations, no default config available")

        @debug_times("repos")
        async def _load_repos() -> None:
            if jsonnet_config.default_repo_config is not None:
                async for repo in _load_repos_from_provider(
                    github_id,
                    provider,
                    jsonnet_config,
                    app_installations,
                    repo_filter,
                    expected_org,
                    exclude_teams,
                    exclude_environments,
                ):
                    org.add_repository(repo)
            else:
                _logger.debug("not reading repos, no default config available")

        async with asyncer.create_task_group() as task_group:
            task_group.soonify(_load_roles)()
            task_group.soonify(_load_teams)()
            task_group.soonify(_load_webhooks)()
            task_group.soonify(_load_secrets)()
            task_group.soonify(_load_dependabot_secrets)()
            task_group.soonify(_load_codespaces_secrets)()
            task_group.soonify(_load_variables)()
            task_group.soonify(_load_rulesets)()
            task_group.soonify(_load_code_security_configurations)()
            task_group.soonify(_load_actions_policies)()
            task_group.soonify(_load_repos)()

        # the configurations attached to repositories are only known once both have been loaded,
        # without any configuration, repositories are known to have none attached
        if jsonnet_config.default_org_code_security_configuration_config is not None:
            await _load_code_security_configuration_attachments(org, github_id, provider)

        return org


async def _enrich_user_bypass_actors(rulesets: list[dict[str, Any]], provider: GitHubProvider) -> None:
    user_ids = {
        actor["actor_id"]
        for ruleset in rulesets
        for actor in ruleset.get("bypass_actors", [])
        if actor.get("actor_type") == "User" and actor.get("actor_id") is not None
    }
    if not user_ids:
        return

    user_logins = await provider.get_user_logins(user_ids)
    for ruleset in rulesets:
        for actor in ruleset.get("bypass_actors", []):
            if actor.get("actor_type") == "User" and actor.get("actor_id") in user_logins:
                actor["user_login"] = user_logins[actor["actor_id"]]


async def _enrich_workflow_repositories(rulesets: list[dict[str, Any]], provider: GitHubProvider) -> None:
    # GitHub only provides the id of the repository of a required workflow
    workflows = [
        workflow
        for ruleset in rulesets
        for rule in ruleset.get("rules") or []
        if rule.get("type") == "workflows"
        for workflow in (rule.get("parameters") or {}).get("workflows") or []
        if workflow.get("repository_id") is not None
    ]
    if not workflows:
        return

    repo_names = await provider.get_repo_full_names({workflow["repository_id"] for workflow in workflows})
    for workflow in workflows:
        if workflow["repository_id"] in repo_names:
            workflow["repository_name"] = repo_names[workflow["repository_id"]]


async def _enrich_team_bypass_reviewers(
    configurations: list[dict[str, Any]], github_id: str, provider: GitHubProvider
) -> None:
    def team_reviewers() -> Iterator[dict[str, Any]]:
        for configuration in configurations:
            options = configuration.get("secret_scanning_delegated_bypass_options") or {}
            for reviewer in options.get("reviewers") or []:
                if reviewer.get("reviewer_type") == "TEAM":
                    yield reviewer

    if not any(True for _ in team_reviewers()):
        return

    teams = {team["id"]: f"{github_id}/{team['slug']}" for team in await provider.get_org_teams(github_id)}
    for reviewer in team_reviewers():
        if reviewer.get("reviewer_id") in teams:
            reviewer["team_slug"] = teams[reviewer["reviewer_id"]]


async def _enrich_actions_policy_actors(
    policies: list[dict[str, Any]],
    github_id: str,
    provider: GitHubProvider,
    app_installations: dict[str, str],
    teams: dict[str, str] | None = None,
) -> None:
    """
    Adds the names of the allowed actors of actions policies, GitHub only provides their ids: 'user_login' for users
    and bots, 'team_slug' for teams and 'app_slug' for apps installed in the organization. An actor whose name is not
    known is referenced by its type and id.
    """
    actors = [
        actor
        for policy in policies
        for rule in policy.get("rules") or []
        if rule.get("type") == "restrict_actions_actors"
        for actor in (rule.get("parameters") or {}).get("allowed_actors") or []
    ]
    if len(actors) == 0:
        return

    names = await _actions_policy_actor_names(actors, github_id, provider, app_installations, teams)
    for actor in actors:
        if (name_key_and_names := names.get(actor.get("type"))) is not None:
            name_key, names_by_id = name_key_and_names
            if (name := names_by_id.get(str(actor.get("id")))) is not None:
                actor[name_key] = name


async def _actions_policy_actor_names(
    actors: list[dict[str, Any]],
    github_id: str,
    provider: GitHubProvider,
    app_installations: dict[str, str],
    teams: dict[str, str] | None,
) -> dict[str, tuple[str, dict[str, str]]]:
    """
    Returns, by actor type, the key of the name of an actor and the names by id of the actors of this type, only the
    names of the given actors are retrieved.
    """
    user_ids = {actor["id"] for actor in actors if actor.get("type") in ("User", "Bot") and "id" in actor}
    user_logins = (
        {str(user_id): login for user_id, login in (await provider.get_user_logins(user_ids)).items()}
        if len(user_ids) > 0
        else {}
    )

    if teams is None and any(actor.get("type") == "Team" for actor in actors):
        teams = {str(team["id"]): f"{github_id}/{team['slug']}" for team in await provider.get_org_teams(github_id)}

    return {
        "User": ("user_login", user_logins),
        "Bot": ("user_login", user_logins),
        "Team": ("team_slug", teams or {}),
        "App": ("app_slug", app_installations),
    }


def _add_code_security_configurations(
    org: GitHubOrganization, github_id: str, configurations: list[dict[str, Any]]
) -> None:
    models = [OrganizationCodeSecurityConfiguration.from_provider_data(github_id, x) for x in configurations]

    # only configurations of the organization are managed, predefined configurations (e.g. GitHub recommended)
    # and configurations of the enterprise are only retained to plan the repositories they are attached to
    for model in models:
        if model.is_organization_configuration():
            org.add_code_security_configuration(model)

    org.set_live_code_security_configurations(models)


async def _load_attached_code_security_configurations(
    org: GitHubOrganization, github_id: str, provider: GitHubProvider
) -> None:
    """
    Retrieves the id of the code security configuration attached to each repository, for all configurations
    retrieved from GitHub. A failure aborts, as repositories could be planned with settings that conflict with
    the configuration attached to them otherwise.
    """
    attached_configurations: dict[str, int] = {}
    for configuration in org.live_code_security_configurations or []:
        for repo_name in await provider.get_org_code_security_configuration_repositories(github_id, configuration.id):
            # the names of repositories are case-insensitive on GitHub
            attached_configurations[repo_name.lower()] = configuration.id

    org.set_attached_code_security_configurations(attached_configurations)


async def _load_code_security_configuration_attachments(
    org: GitHubOrganization, github_id: str, provider: GitHubProvider
) -> None:
    await _load_attached_code_security_configurations(org, github_id, provider)

    # repositories only reference managed configurations
    managed_configurations = {x.id: x.name for x in org.code_security_configurations}
    attached_configurations = org.attached_code_security_configurations or {}
    for repo in org.repositories:
        configuration_id = attached_configurations.get(repo.name.lower())
        repo.code_security_configuration = (
            managed_configurations.get(configuration_id) if configuration_id is not None else None
        )


def _plan_code_security_configuration(
    current_configuration: OrganizationCodeSecurityConfiguration,
    expected_configuration: OrganizationCodeSecurityConfiguration | None,
    compared_configuration: OrganizationCodeSecurityConfiguration | None,
    deleted_configurations: set[str],
) -> OrganizationCodeSecurityConfiguration | None:
    """
    Returns a current code security configuration as it is once the patches are applied, None if it is deleted.
    Only the configurations of the organization are changed by the expected ones, and only if a patch updates them,
    i.e. if the expected configuration differs from the one it is compared to: an update sends all its settings,
    while its default for new repositories is set separately.
    """
    if not current_configuration.is_organization_configuration():
        return current_configuration

    if current_configuration.name in deleted_configurations:
        return None

    if expected_configuration is None:
        return current_configuration

    changes: dict[str, Any] | None = (
        expected_configuration.get_difference_from(compared_configuration)
        if compared_configuration is not None
        else None
    )
    updated_keys = {
        field.name
        for field in expected_configuration.model_fields()
        if changes is None
        or (field.name == "default_for_new_repos" and field.name in changes)
        or (field.name != "default_for_new_repos" and any(key != "default_for_new_repos" for key in changes))
    }

    return current_configuration.overlaid_with(expected_configuration, updated_keys)


def _get_attached_code_security_configurations(
    current_organization: GitHubOrganization,
    configurations: list[tuple[OrganizationCodeSecurityConfiguration, OrganizationCodeSecurityConfiguration | None]],
) -> dict[str, tuple[OrganizationCodeSecurityConfiguration, OrganizationCodeSecurityConfiguration | None]]:
    """
    Returns the current and planned configuration attached to each repository, by the id retrieved from GitHub,
    or if attachments were not retrieved, e.g. for an organization loaded from a file, by the name of the managed
    configuration the repository references.
    """
    attached_configurations = current_organization.attached_code_security_configurations
    if attached_configurations is not None:
        by_id = {
            current.id: (current, planned) for current, planned in configurations if is_set_and_present(current.id)
        }
        return {
            repo_name: by_id[configuration_id]
            for repo_name, configuration_id in attached_configurations.items()
            if configuration_id in by_id
        }

    by_name = {
        current.name: (current, planned)
        for current, planned in configurations
        if current.is_organization_configuration()
    }
    return {
        repo.name.lower(): by_name[repo.code_security_configuration]
        for repo in current_organization.repositories
        if is_set_and_present(repo.code_security_configuration) and repo.code_security_configuration in by_name
    }


class _TeamIdentityProviderGroupLoader:
    """
    Retrieves the identity provider groups connected to the teams of an organization.

    The groups are only retrieved if supported by the default configuration, and a mechanism
    is skipped for the remaining teams once it is not available for the organization.
    """

    def __init__(self, provider: GitHubProvider, github_id: str, jsonnet_config: JsonnetConfig) -> None:
        self._provider = provider
        self._github_id = github_id
        self._load_external_groups = "external_group_id" in (jsonnet_config.default_team_config or {})
        self._external_groups_available = self._load_external_groups
        self._team_sync_available = jsonnet_config.default_team_sync_config is not None

    async def add_external_groups(self, team_slug: str, team_data: dict[str, Any]) -> None:
        if not self._load_external_groups:
            return

        external_groups = None
        if self._external_groups_available:
            external_groups = await self._provider.get_org_team_external_groups(self._github_id, team_slug)
            self._external_groups_available = external_groups is not None

        # if external groups are not available, the team is not connected to any
        team_data["external_groups"] = external_groups or []

    async def get_team_sync_groups(self, team_slug: str) -> list[TeamSync]:
        if not self._team_sync_available:
            return []

        groups = await self._provider.get_org_team_sync_groups(self._github_id, team_slug)
        self._team_sync_available = groups is not None
        return [TeamSync.from_provider_data(self._github_id, group) for group in groups or []]


_warned_unavailable_secrets: set[tuple[str, SecretScope]] = set()


def _skip_unavailable_secrets(
    error: SecretsNotAvailableError, github_id: str, declared_secrets: Iterable[Any] | None
) -> None:
    """
    Skip secrets that GitHub does not make available, e.g. Codespaces secrets of an organization
    for which Codespaces is not enabled.

    Declared secrets cannot be compared with the live state, so that is an error instead.
    """
    if is_set_and_present(declared_secrets) and len(list(declared_secrets)) > 0:  # type: ignore[arg-type]
        raise RuntimeError(
            f"{error}\nThe configuration of '{github_id}' declares {error.scope.value} secrets which cannot be "
            f"managed, remove them or make the secrets available."
        ) from error

    # repositories are processed one by one, warn only once per organization and scope
    if (github_id, error.scope) not in _warned_unavailable_secrets:
        _warned_unavailable_secrets.add((github_id, error.scope))
        _logger.warning(
            "%s secrets of '%s' are not available (GitHub answers 404 for '%s'), they are skipped",
            error.scope.value,
            github_id,
            error.path,
        )


async def _process_single_repo(
    gh_client: GitHubProvider,
    github_id: str,
    repo_name: str,
    jsonnet_config: JsonnetConfig,
    teams: dict[str, Any],
    repo_permissions: dict[str, list[dict[str, Any]]] | None,
    app_installations: dict[str, str],
    expected_org: GitHubOrganization | None = None,
    exclude_teams: ExclusionPatterns | None = None,
    exclude_environments: ExclusionPatterns | None = None,
) -> tuple[str, Repository]:
    rest_api = gh_client.rest_api

    # get repo data
    github_repo_data = await rest_api.repo.get_repo_data(github_id, repo_name)
    repo = Repository.from_provider_data(github_id, github_repo_data)

    is_private = github_repo_data.get("private", False)
    expected_repo = expected_org.get_repository_by_name_or_alias(repo_name) if expected_org is not None else None
    # only the workflow settings defined by the default config, or configured explicitly, are retrieved
    default_repo_workflows = (jsonnet_config.default_repo_config or {}).get("workflows") or {}
    workflow_included_keys = {k for k, v in default_repo_workflows.items() if v is not None}
    if expected_repo is not None:
        workflow_included_keys.update(_configured_keys(expected_repo.workflows))

    # the other resources of the repo do not depend on each other, they are retrieved concurrently
    async with task_group() as group:
        workflows = group.create_task(
            rest_api.repo.get_workflow_settings(
                github_id, repo_name, is_private=is_private, included_keys=workflow_included_keys
            )
        )
        branch_protection_rules = group.create_task(
            _load_resources(
                jsonnet_config.default_branch_protection_rule_config,
                "branch protection rules",
                lambda: gh_client.get_branch_protection_rules(github_id, repo_name),
                partial(BranchProtectionRule.from_provider_data, github_id),
            )
        )
        rulesets = group.create_task(
            _load_resources(
                jsonnet_config.default_repo_ruleset_config,
                "repo rulesets",
                lambda: _get_repo_rulesets(gh_client, github_id, repo_name, teams, app_installations),
                partial(RepositoryRuleset.from_provider_data, github_id),
            )
        )
        actions_policies = group.create_task(
            _load_resources(
                jsonnet_config.default_repo_actions_policy_config,
                "repo actions policies",
                lambda: _get_repo_actions_policies(gh_client, github_id, repo_name, teams, app_installations),
                partial(RepositoryActionsPolicy.from_provider_data, github_id),
            )
        )
        webhooks = group.create_task(
            _load_resources(
                jsonnet_config.default_org_webhook_config,
                "repo webhooks",
                lambda: rest_api.repo.get_webhooks(github_id, repo_name),
                partial(RepositoryWebhook.from_provider_data, github_id),
            )
        )
        secrets = group.create_task(
            _load_resources(
                jsonnet_config.default_repo_secret_config,
                "repo secrets",
                lambda: gh_client.get_repo_secrets(github_id, repo_name),
                partial(RepositorySecret.from_provider_data, github_id),
            )
        )
        dependabot_secrets = group.create_task(
            _load_resources(
                jsonnet_config.default_repo_dependabot_secret_config,
                "repo Dependabot secrets",
                lambda: gh_client.get_repo_dependabot_secrets(github_id, repo_name),
                partial(RepositoryDependabotSecret.from_provider_data, github_id),
            )
        )
        codespaces_secrets = group.create_task(
            _load_resources(
                jsonnet_config.default_repo_codespaces_secret_config,
                "repo Codespaces secrets",
                lambda: _get_repo_codespaces_secrets(gh_client, github_id, repo_name, expected_repo),
                partial(RepositoryCodespacesSecret.from_provider_data, github_id),
            )
        )
        variables = group.create_task(
            _load_resources(
                jsonnet_config.default_repo_variable_config,
                "repo variables",
                lambda: rest_api.repo.get_variables(github_id, repo_name),
                partial(RepositoryVariable.from_provider_data, github_id),
            )
        )
        environments = group.create_task(
            _load_repo_environments(
                gh_client, github_id, repo_name, jsonnet_config, expected_repo, exclude_environments
            )
        )

    repo.workflows = RepositoryWorkflowSettings.from_provider_data(github_id, workflows.result())
    _set_team_permissions(repo, repo_name, repo_permissions, jsonnet_config, expected_repo, exclude_teams)

    for rule in branch_protection_rules.result():
        repo.add_branch_protection_rule(rule)
    for ruleset in rulesets.result():
        repo.add_ruleset(ruleset)
    for policy in actions_policies.result():
        repo.add_actions_policy(policy)
    for webhook in webhooks.result():
        repo.add_webhook(webhook)
    for secret in secrets.result():
        repo.add_secret(secret)
    for dependabot_secret in dependabot_secrets.result():
        repo.add_dependabot_secret(dependabot_secret)
    for codespaces_secret in codespaces_secrets.result():
        repo.add_codespaces_secret(codespaces_secret)
    for variable in variables.result():
        repo.add_variable(variable)
    for env in environments.result():
        repo.add_environment(env)

    _logger.debug("done retrieving data for repo '%s'", repo_name)

    return repo_name, repo


async def _load_resources(
    default_config: dict[str, Any] | None,
    description: str,
    get_provider_data: Callable[[], Awaitable[list[dict[str, Any]]]],
    from_provider_data: Callable[[dict[str, Any]], MT],
) -> list[MT]:
    """Retrieves the resources of a kind, only if the default config defines them, otherwise they are not requested."""
    if default_config is None:
        _logger.debug("not reading %s, no default config available", description)
        return []

    return [from_provider_data(data) for data in await get_provider_data()]


def _set_team_permissions(
    repo: Repository,
    repo_name: str,
    repo_permissions: dict[str, list[dict[str, Any]]] | None,
    jsonnet_config: JsonnetConfig,
    expected_repo: Repository | None,
    exclude_teams: ExclusionPatterns | None,
) -> None:
    if repo_permissions is None:
        repo.unset_team_permissions()
        return

    repo_permission = repo_permissions.get(repo_name, [])
    # permissions of excluded teams are managed outside otterdog, unless the repo explicitly declares them.
    # without an expected repo (e.g. import), keep the teams declared by the default repo config.
    declared_permissions = (
        expected_repo.team_permissions
        if expected_repo is not None
        else (jsonnet_config.default_repo_config or {}).get("team_permissions")
    )
    declared_teams = set(declared_permissions) if is_set_and_present(declared_permissions) else set()
    repo.set_team_permissions(
        {
            entry["name"]: entry["permission"]
            for entry in repo_permission
            if exclude_teams is None or not exclude_teams.match(entry["name"]) or entry["name"] in declared_teams
        }
    )


async def _get_repo_rulesets(
    gh_client: GitHubProvider,
    github_id: str,
    repo_name: str,
    teams: dict[str, Any],
    app_installations: dict[str, str],
) -> list[dict[str, Any]]:
    rulesets = await gh_client.rest_api.repo.get_rulesets(github_id, repo_name)

    for github_ruleset in rulesets:
        _enrich_bypass_actor_slugs(github_ruleset, teams, app_installations)
        _enrich_status_check_app_slugs(github_ruleset, app_installations)

    await _enrich_user_bypass_actors(rulesets, gh_client)
    await _enrich_workflow_repositories(rulesets, gh_client)
    return rulesets


async def _get_repo_actions_policies(
    gh_client: GitHubProvider,
    github_id: str,
    repo_name: str,
    teams: dict[str, Any],
    app_installations: dict[str, str],
) -> list[dict[str, Any]]:
    policies = await gh_client.get_repo_actions_policies(github_id, repo_name)
    await _enrich_actions_policy_actors(policies, github_id, gh_client, app_installations, teams)
    return policies


def _enrich_bypass_actor_slugs(ruleset: dict[str, Any], teams: dict[str, Any], app_installations: dict[str, str]):
    # FIXME: need to associate an app id to its slug
    #        GitHub does not support that atm, so we lookup the currently installed
    #        apps for an organization which provide a mapping from id to slug.
    for actor in ruleset.get("bypass_actors", []):
        actor_type = actor.get("actor_type", None)
        actor_id = str(actor.get("actor_id", 0))

        if actor_type == "Integration" and actor_id in app_installations:
            actor["app_slug"] = app_installations[actor_id]
        elif actor_type == "Team" and actor_id in teams:
            actor["team_slug"] = teams[actor_id]


def _enrich_status_check_app_slugs(ruleset: dict[str, Any], app_installations: dict[str, str]):
    for rule in ruleset.get("rules", []):
        if rule.get("type", None) != "required_status_checks":
            continue

        for status_check in rule.get("parameters", {}).get("required_status_checks", []):
            integration_id = str(status_check.get("integration_id", 0))
            if integration_id in app_installations:
                status_check["app_slug"] = app_installations[integration_id]


async def _get_repo_codespaces_secrets(
    gh_client: GitHubProvider,
    github_id: str,
    repo_name: str,
    expected_repo: Repository | None,
) -> list[dict[str, Any]]:
    try:
        return await gh_client.get_repo_codespaces_secrets(github_id, repo_name)
    except SecretsNotAvailableError as ex:
        _skip_unavailable_secrets(
            ex, github_id, expected_repo.codespaces_secrets if expected_repo is not None else None
        )
        return []


async def _load_repo_environments(
    gh_client: GitHubProvider,
    github_id: str,
    repo_name: str,
    jsonnet_config: JsonnetConfig,
    expected_repo: Repository | None,
    exclude_environments: ExclusionPatterns | None,
) -> list[Environment]:
    if jsonnet_config.default_environment_config is None:
        _logger.debug("not reading environments, no default config available")
        return []

    # environments managed outside otterdog are ignored, unless the repo explicitly declares them.
    declared_environments = (
        {env.name for env in expected_repo.environments}
        if expected_repo is not None and is_set_and_present(expected_repo.environments)
        else set()
    )

    environments = []
    for github_environment in await gh_client.rest_api.repo.get_environments(github_id, repo_name):
        env = Environment.from_provider_data(github_id, github_environment)
        env.repo_name = repo_name

        if (
            exclude_environments is not None
            and exclude_environments.match(env.name)
            and env.name not in declared_environments
        ):
            _logger.debug("ignoring excluded environment '%s' of repo '%s'", env.name, repo_name)
            continue

        environments.append(env)

    async with task_group() as group:
        for env in environments:
            group.create_task(_load_environment_resources(gh_client, github_id, repo_name, env, jsonnet_config))

    return environments


async def _load_environment_resources(
    gh_client: GitHubProvider,
    github_id: str,
    repo_name: str,
    env: Environment,
    jsonnet_config: JsonnetConfig,
) -> None:
    async with task_group() as group:
        secrets = group.create_task(
            _load_resources(
                jsonnet_config.default_environment_secret_config,
                "environment secrets",
                lambda: gh_client.get_environment_secrets(github_id, repo_name, env.name),
                partial(EnvironmentSecret.from_provider_data, github_id),
            )
        )
        variables = group.create_task(
            _load_resources(
                jsonnet_config.default_environment_variable_config,
                "environment variables",
                lambda: gh_client.rest_api.repo.get_environment_variables(github_id, repo_name, env.name),
                partial(EnvironmentVariable.from_provider_data, github_id),
            )
        )

    for secret in secrets.result():
        env.add_secret(secret)
    for variable in variables.result():
        env.add_variable(variable)


def build_repo_permissions(teams: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """
    Convert the output from the graphql call, which is team-centric, to a repository
    centric structure.
    """

    repo_permissions: dict[str, list[dict[str, Any]]] = {}
    for team in teams:
        team_slug = team["slug"]

        # List of repo edges of this team
        edges = team.get("repositories", {}).get("edges", [])

        for edge in edges:
            repo_name = edge["node"]["name"]
            permission = edge["permission"]

            if repo_name not in repo_permissions:
                repo_permissions[repo_name] = []

            repo_permissions[repo_name].append({"name": team_slug, "permission": permission})
    return repo_permissions


async def _load_repos_from_provider(
    github_id: str,
    provider: GitHubProvider,
    jsonnet_config: JsonnetConfig,
    app_installations: dict[str, str],
    repo_filter: str | None = None,
    expected_org: GitHubOrganization | None = None,
    exclude_teams: ExclusionPatterns | None = None,
    exclude_environments: ExclusionPatterns | None = None,
) -> AsyncIterator[Repository]:
    import fnmatch

    repo_names = await provider.get_repos(github_id)

    if repo_filter is not None:
        repo_names = fnmatch.filter(repo_names, repo_filter)

    teams = {str(team["id"]): f"{github_id}/{team['slug']}" for team in await provider.get_org_teams(github_id)}

    default_org_repo = Repository.from_model_data(jsonnet_config.default_repo_config)
    if is_set_and_present(default_org_repo.team_permissions):
        repo_permissions = build_repo_permissions(await provider.get_team_permissions(github_id))
    else:
        repo_permissions = None

    # the requests sent concurrently are limited by the provider, this only bounds the repos in progress
    sem = asyncio.Semaphore(_MAX_CONCURRENT_REPOS)

    async def safe_process(repo_name):
        async with sem:
            return await _process_single_repo(
                provider,
                github_id,
                repo_name,
                jsonnet_config,
                teams,
                repo_permissions,
                app_installations,
                expected_org,
                exclude_teams,
                exclude_environments,
            )

    async with task_group() as group:
        tasks = [group.create_task(safe_process(repo_name)) for repo_name in repo_names]

    for task in tasks:
        _, repo_data = task.result()
        yield repo_data
