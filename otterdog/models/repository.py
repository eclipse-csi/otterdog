#  *******************************************************************************
#  Copyright (c) 2023-2025 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING, Any, ClassVar, Self, cast

from jsonbender import F, Forall, If, K, OptionalS, S  # type: ignore

from otterdog.models import (
    CostPolicy,
    FailureType,
    LivePatch,
    LivePatchContext,
    LivePatchHandler,
    LivePatchType,
    ModelObject,
    PatchContext,
    ValidationContext,
)
from otterdog.utils import (
    UNSET,
    Change,
    IndentingPrinter,
    associate_by_key,
    is_set_and_present,
    is_set_and_valid,
    unwrap,
    write_patch_object_as_json,
)

from .branch_protection_rule import BranchProtectionRule
from .environment import Environment
from .repo_actions_policy import RepositoryActionsPolicy
from .repo_codespaces_secret import RepositoryCodespacesSecret
from .repo_dependabot_secret import RepositoryDependabotSecret
from .repo_ruleset import RepositoryRuleset
from .repo_secret import RepositorySecret
from .repo_variable import RepositoryVariable
from .repo_webhook import RepositoryWebhook
from .repo_workflow_settings import RepositoryWorkflowSettings

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from otterdog.jsonnet import JsonnetConfig
    from otterdog.providers.github import GitHubProvider

    from .github_organization import GitHubOrganization
    from .organization_code_security_configuration import (
        CodeSecurityConfigurationPlan,
        OrganizationCodeSecurityConfiguration,
    )
    from .organization_settings import OrganizationSettings


@dataclasses.dataclass
class Repository(ModelObject):
    """
    Represents a Repository of an Organization.
    """

    id: int = dataclasses.field(metadata={"external_only": True})
    node_id: str = dataclasses.field(metadata={"external_only": True})
    name: str = dataclasses.field(metadata={"key": True})
    description: str | None
    homepage: str | None
    private: bool
    has_discussions: bool
    has_issues: bool
    has_projects: bool
    has_wiki: bool
    is_template: bool
    template_repository: str | None = dataclasses.field(metadata={"read_only": True})
    topics: list[str]
    default_branch: str
    allow_rebase_merge: bool
    allow_merge_commit: bool
    allow_squash_merge: bool
    allow_auto_merge: bool
    delete_branch_on_merge: bool
    allow_update_branch: bool
    squash_merge_commit_title: str
    squash_merge_commit_message: str
    merge_commit_title: str
    merge_commit_message: str
    archived: bool
    allow_forking: bool
    web_commit_signoff_required: bool
    immutable_releases_enabled: bool
    secret_scanning: str
    secret_scanning_push_protection: str
    dependabot_alerts_enabled: bool
    dependabot_security_updates_enabled: bool
    private_vulnerability_reporting_enabled: bool

    code_scanning_default_setup_enabled: bool
    code_scanning_default_query_suite: str
    code_scanning_default_languages: list[str]

    gh_pages_build_type: str
    gh_pages_source_branch: str | None
    gh_pages_source_path: str | None
    gh_pages_visibility: str
    gh_pages_cname: str | None
    gh_pages_https_enforced: bool

    custom_properties: dict[str, str | list[str]] | None

    forked_repository: str | None = dataclasses.field(metadata={"model_only": True})
    fork_default_branch_only: bool = dataclasses.field(metadata={"model_only": True})

    workflows: RepositoryWorkflowSettings = dataclasses.field(metadata={"embedded_model": True})
    team_permissions: dict[str, str] | None
    code_security_configuration: str | None

    # model only fields
    aliases: list[str] = dataclasses.field(metadata={"model_only": True}, default_factory=list)
    post_process_template_content: list[str] = dataclasses.field(metadata={"model_only": True}, default_factory=list)
    auto_init: bool = dataclasses.field(metadata={"model_only": True}, default=False)

    # nested model fields
    webhooks: list[RepositoryWebhook] = dataclasses.field(metadata={"nested_model": True}, default_factory=list)
    secrets: list[RepositorySecret] = dataclasses.field(metadata={"nested_model": True}, default_factory=list)
    # These collections map to the repository Dependabot and Codespaces APIs,
    # whose secret names are independent from repository Actions secrets.
    dependabot_secrets: list[RepositoryDependabotSecret] = dataclasses.field(
        metadata={"nested_model": True}, default_factory=list
    )
    codespaces_secrets: list[RepositoryCodespacesSecret] = dataclasses.field(
        metadata={"nested_model": True}, default_factory=list
    )
    variables: list[RepositoryVariable] = dataclasses.field(metadata={"nested_model": True}, default_factory=list)
    branch_protection_rules: list[BranchProtectionRule] = dataclasses.field(
        metadata={"nested_model": True}, default_factory=list
    )
    rulesets: list[RepositoryRuleset] = dataclasses.field(metadata={"nested_model": True}, default_factory=list)
    actions_policies: list[RepositoryActionsPolicy] = dataclasses.field(
        metadata={"nested_model": True}, default_factory=list
    )
    environments: list[Environment] = dataclasses.field(metadata={"nested_model": True}, default_factory=list)

    _security_properties: ClassVar[list[str]] = [
        "secret_scanning",
        "secret_scanning_push_protection",
        "dependabot_security_updates_enabled",
    ]

    _additional_security_properties: ClassVar[list[str]] = [
        "private_vulnerability_reporting_enabled",
    ]

    # An archived repository is read-only. These are the settings and the changes of nested resources that GitHub
    # still accepts on it, measured on a test organization (#735). While a repository stays archived, otterdog
    # ignores the differences of everything else, as GitHub rejects them; a setting or nested resource that is not
    # listed here is ignored until it is shown to be accepted. An accepted change of an environment covers its secrets,
    # variables and deployment branch policies, which GitHub accepts too.
    _modifiable_fields_in_archived_repos: ClassVar[set[str]] = {
        "archived",
        "topics",
        "custom_properties",
        "team_permissions",
        "code_security_configuration",
        "immutable_releases_enabled",
    }

    _modifiable_nested_models_in_archived_repos: ClassVar[dict[str, set[LivePatchType]]] = {
        "secrets": {LivePatchType.ADD, LivePatchType.CHANGE, LivePatchType.REMOVE},
        "dependabot_secrets": {LivePatchType.ADD, LivePatchType.CHANGE, LivePatchType.REMOVE},
        "codespaces_secrets": {LivePatchType.ADD, LivePatchType.CHANGE, LivePatchType.REMOVE},
        "variables": {LivePatchType.ADD, LivePatchType.CHANGE, LivePatchType.REMOVE},
        "environments": {LivePatchType.ADD, LivePatchType.CHANGE, LivePatchType.REMOVE},
        # GitHub rejects new webhooks, but accepts updating and deleting existing ones
        "webhooks": {LivePatchType.CHANGE, LivePatchType.REMOVE},
    }

    _gh_pages_properties: ClassVar[list[str]] = [
        "gh_pages_source_branch",
        "gh_pages_source_path",
        "gh_pages_visibility",
        "gh_pages_cname",
        "gh_pages_https_enforced",
    ]

    _gh_pages_domain_properties: ClassVar[list[str]] = [
        "gh_pages_cname",
        "gh_pages_https_enforced",
    ]

    _gh_pages_legacy_properties: ClassVar[list[str]] = [
        "gh_pages_source_branch",
        "gh_pages_source_path",
    ]

    _code_scanning_properties: ClassVar[list[str]] = [
        "code_scanning_default_query_suite",
        "code_scanning_default_languages",
    ]

    _valid_code_scanning_languages: ClassVar[set[str]] = {
        "actions",
        "c-cpp",
        "csharp",
        "go",
        "java-kotlin",
        "javascript",
        "javascript-typescript",  # deprecated, translated to "javascript" and "typescript"
        "python",
        "ruby",
        "swift",
        "rust",
        "typescript",
    }

    _combined_code_scanning_languages: ClassVar[set[str]] = {"javascript", "typescript"}

    _deprecated_code_scanning_languages: ClassVar[dict[str, list[str]]] = {
        "javascript-typescript": ["javascript", "typescript"],
    }

    _valid_team_permissions: ClassVar[dict[str, str]] = {
        "pull": "pull",
        "triage": "triage",
        "push": "push",
        "maintain": "maintain",
        "admin": "admin",
        "READ": "pull",
        "TRIAGE": "triage",
        "WRITE": "push",
        "MAINTAIN": "maintain",
        "ADMIN": "admin",
    }

    @property
    def model_object_name(self) -> str:
        return "repository"

    def is_cost_related(self, cost_policy: CostPolicy) -> bool:
        """Private repositories can incur costs when they are created."""
        return self.private is True or super().is_cost_related(cost_policy)

    def changes_are_cost_related(self, changes: dict[str, Change]) -> bool:
        """
        Mark a change from public to private as potentially cost-increasing, as well as attaching a
        code security configuration to a private repository, if it might enable licensed features.
        """
        private_change = changes.get("private")
        code_security_configuration_change = changes.get("code_security_configuration")
        return (
            (private_change is not None and private_change.from_value is False and private_change.to_value is True)
            or (
                self.private is True
                and code_security_configuration_change is not None
                and is_set_and_present(code_security_configuration_change.to_value)
                and self.licensed_code_security_configuration is not False
            )
            or super().changes_are_cost_related(changes)
        )

    def __post_init__(self) -> None:
        super().__post_init__()

        # stamp the repository name onto each environment so that nested environment
        # secrets / variables can address the correct REST endpoints later on, see
        # Environment.repo_name.
        for env in self.environments:
            env.repo_name = self.name

        # whether the code security configuration the repository specifies enables a licensed product,
        # set when generating patches, None if not known
        self.licensed_code_security_configuration: bool | None = None

    def get_all_names(self) -> list[str]:
        return [self.name, *self.aliases]

    def get_all_key_values(self) -> list[Any]:
        return self.get_all_names()

    def add_branch_protection_rule(self, rule: BranchProtectionRule) -> None:
        self.branch_protection_rules.append(rule)

    def set_branch_protection_rules(self, rules: list[BranchProtectionRule]) -> None:
        self.branch_protection_rules = rules

    def add_ruleset(self, rule: RepositoryRuleset) -> None:
        self.rulesets.append(rule)

    def set_rulesets(self, rules: list[RepositoryRuleset]) -> None:
        self.rulesets = rules

    def add_actions_policy(self, policy: RepositoryActionsPolicy) -> None:
        self.actions_policies.append(policy)

    def set_actions_policies(self, policies: list[RepositoryActionsPolicy]) -> None:
        self.actions_policies = policies

    def add_webhook(self, webhook: RepositoryWebhook) -> None:
        self.webhooks.append(webhook)

    def get_webhook(self, url: str) -> RepositoryWebhook | None:
        return next(filter(lambda x: x.url == url, self.webhooks), None)  # type: ignore

    def set_webhooks(self, webhooks: list[RepositoryWebhook]) -> None:
        self.webhooks = webhooks

    def add_secret(self, secret: RepositorySecret) -> None:
        self.secrets.append(secret)

    def get_secret(self, name: str) -> RepositorySecret | None:
        return next(filter(lambda x: x.name == name, self.secrets), None)  # type: ignore

    def set_secrets(self, secrets: list[RepositorySecret]) -> None:
        self.secrets = secrets

    def add_dependabot_secret(self, secret: RepositoryDependabotSecret) -> None:
        self.dependabot_secrets.append(secret)

    def get_dependabot_secret(self, name: str) -> RepositoryDependabotSecret | None:
        return next(filter(lambda x: x.name == name, self.dependabot_secrets), None)

    def set_dependabot_secrets(self, secrets: list[RepositoryDependabotSecret]) -> None:
        self.dependabot_secrets = secrets

    def add_codespaces_secret(self, secret: RepositoryCodespacesSecret) -> None:
        self.codespaces_secrets.append(secret)

    def get_codespaces_secret(self, name: str) -> RepositoryCodespacesSecret | None:
        return next(filter(lambda x: x.name == name, self.codespaces_secrets), None)

    def set_codespaces_secrets(self, secrets: list[RepositoryCodespacesSecret]) -> None:
        self.codespaces_secrets = secrets

    def add_variable(self, variable: RepositoryVariable) -> None:
        self.variables.append(variable)

    def get_variable(self, name: str) -> RepositoryVariable | None:
        return next(filter(lambda x: x.name == name, self.variables), None)  # type: ignore

    def set_variables(self, variables: list[RepositoryVariable]) -> None:
        self.variables = variables

    def add_environment(self, environment: Environment) -> None:
        self.environments.append(environment)

    def get_environment(self, name: str) -> Environment | None:
        return next(filter(lambda x: x.name == name, self.environments), None)

    def set_environments(self, environments: list[Environment]) -> None:
        self.environments = environments

    def set_team_permissions(self, permissions: dict[str, str]) -> None:
        self.team_permissions = {
            team: self._valid_team_permissions.get(perm, perm) for team, perm in permissions.items()
        }

    def unset_team_permissions(self) -> None:
        # we explicitly set the team_permissions to UNSET to mark that this property shall not be used
        # ignore type checking here as we do not explicitly add the UNSET type yet for all properties
        self.team_permissions = UNSET  # type: ignore

    def coerce_from_org_settings(self, org_settings: OrganizationSettings, for_patch: bool = False) -> Repository:
        copy = dataclasses.replace(self)

        if org_settings.has_organization_projects is False:
            copy.has_projects = UNSET  # type: ignore

        if org_settings.web_commit_signoff_required is True:
            copy.web_commit_signoff_required = UNSET  # type: ignore

        if org_settings.plan != "enterprise":
            copy.gh_pages_visibility = UNSET  # type: ignore

        if self._org_enforces_immutable_releases(org_settings):
            copy.immutable_releases_enabled = UNSET  # type: ignore

        if is_set_and_present(self.custom_properties):
            for custom_property in org_settings.custom_properties:
                current_property_value = self.custom_properties.get(custom_property.name, None)
                if current_property_value is None and for_patch is False:
                    if custom_property.required is True:
                        if custom_property.default_value is None:
                            raise ValueError("unexpected None value")
                        self.custom_properties[custom_property.name] = custom_property.default_value
                elif current_property_value is not None and for_patch is True:
                    if custom_property.required is True:
                        if current_property_value == custom_property.default_value:
                            self.custom_properties.pop(custom_property.name)

        if (
            org_settings.has_discussions
            and org_settings.discussion_source_repository is not None
            and org_settings.discussion_source_repository.endswith(f"/{self.name}")
        ):
            copy.has_discussions = True

        return copy

    def _org_enforces_immutable_releases(self, org_settings: OrganizationSettings) -> bool:
        if org_settings.immutable_releases_enforced_repositories == "all":
            return True

        if org_settings.immutable_releases_enforced_repositories != "selected" or not is_set_and_valid(
            org_settings.immutable_releases_selected_repositories
        ):
            return False

        # repository names are case-insensitive on GitHub, also take aliases of a renamed repository into account
        selected_repositories = {name.lower() for name in org_settings.immutable_releases_selected_repositories}
        return any(name.lower() in selected_repositories for name in self.get_all_names())

    def requires_language_validation(self) -> bool:
        return (
            self.code_scanning_default_setup_enabled is True
            and is_set_and_valid(self.code_scanning_default_languages)
            and len(self.code_scanning_default_languages) > 0
        )

    async def validate_code_scanning_languages(self, context: ValidationContext, parent_object: Any) -> None:
        # Only validate if provider is available and validation is required
        if self.requires_language_validation() and context.provider is not None:
            provider = context.provider
            github_id = cast("GitHubOrganization", parent_object).github_id

            try:
                languages = await provider.rest_api.repo.get_languages(github_id, self.name)
                detected_languages = {lang.lower() for lang in languages}
                # add actions as always detected language
                detected_languages.add("actions")

                # Map of GitHub language names to code scanning language names
                language_mapping = {
                    "c": "c-cpp",
                    "c++": "c-cpp",
                    "cpp": "c-cpp",
                    "c#": "csharp",
                    "go": "go",
                    "java": "java-kotlin",
                    "kotlin": "java-kotlin",
                    "python": "python",
                    "ruby": "ruby",
                    "swift": "swift",
                    "rust": "rust",
                }

                def is_detected(language: str) -> bool:
                    return any(
                        detected_lang == language or language_mapping.get(detected_lang) == language
                        for detected_lang in detected_languages
                    )

                # CodeQL analyzes JavaScript and TypeScript together, so if both are configured, e.g. by the
                # translation of the deprecated 'javascript-typescript', it is sufficient that one is detected.
                configured_languages = {language.lower() for language in self.code_scanning_default_languages}
                combined_languages = (
                    self._combined_code_scanning_languages
                    if self._combined_code_scanning_languages <= configured_languages
                    else set()
                )

                for configured_language in self.code_scanning_default_languages:
                    configured_language_lower = configured_language.lower()

                    is_valid = is_detected(configured_language_lower) or (
                        configured_language_lower in combined_languages
                        and any(is_detected(language) for language in combined_languages)
                    )

                    if not is_valid:
                        context.add_failure(
                            FailureType.ERROR,
                            f"{self.get_model_header(parent_object)} has 'code_scanning_default_languages' "
                            f"configured with '{configured_language}' but this language is not detected "
                            f"in the repository. "
                            f"Detected languages: {', '.join(sorted(languages.keys()))}",
                        )
            except Exception as e:
                # If we can't fetch languages, add a warning but don't fail the validation
                context.add_failure(
                    FailureType.WARNING,
                    f"{self.get_model_header(parent_object)} could not validate 'code_scanning_default_languages': {e}",
                )

    def validate(self, context: ValidationContext, parent_object: Any) -> None:
        github_id = cast("GitHubOrganization", parent_object).github_id
        org_settings = cast("GitHubOrganization", parent_object).settings

        free_plan = org_settings.plan == "free"

        org_has_projects_disabled = org_settings.has_organization_projects is False
        org_web_commit_signoff_required = org_settings.web_commit_signoff_required is True
        org_members_cannot_fork_private_repositories = org_settings.members_can_fork_private_repositories is False

        org_has_discussions_enabled_with_repo_as_source = (
            org_settings.has_discussions is True
            and org_settings.discussion_source_repository == f"{github_id}/{self.name}"
        )

        is_private = self.private is True
        is_public = self.private is False

        allow_forking = self.allow_forking is True
        disallow_forking = self.allow_forking is False

        if is_set_and_present(self.description) and len(self.description) > 350:
            context.add_failure(
                FailureType.ERROR,
                f"{self.get_model_header()} has 'description' that exceeds the maximum allowed length of 350 chars.",
            )

        if is_set_and_valid(self.topics):
            if len(self.topics) > 20:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header()} has more than 20 'topics' defined.",
                )

            for topic in self.topics:
                if not self._valid_topic(topic):
                    context.add_failure(
                        FailureType.ERROR,
                        f"{self.get_model_header()} has defined an invalid topic '{topic}'. "
                        f"Only lower-case, numbers and '-' are allowed characters.",
                    )

        if is_public and disallow_forking:
            context.add_failure(
                FailureType.WARNING,
                f"public {self.get_model_header()} has 'allow_forking' disabled which is not permitted.",
            )

        has_wiki = self.has_wiki is True
        if is_private and has_wiki and free_plan:
            context.add_failure(
                FailureType.WARNING,
                f"private {self.get_model_header()} has 'has_wiki' enabled, which requires at least "
                f"GitHub Team billing, currently using '{org_settings.plan}' plan.",
            )

        has_discussions_disabled = self.has_discussions is False
        if has_discussions_disabled and org_has_discussions_enabled_with_repo_as_source:
            context.add_failure(
                FailureType.ERROR,
                f"{self.get_model_header()} has 'has_discussions' disabled, "
                f"while the organization uses this repo as source repository for discussions.",
            )

        # it seems that 'has_repository_projects' is not really taken into account,
        # the setting 'has_organization_projects' is used to control whether repos can actually have projects.
        if self.has_projects is True and org_has_projects_disabled:
            context.add_failure(
                FailureType.WARNING,
                f"{self.get_model_header()} has 'has_projects' enabled, "
                f"while the organization disables 'has_organization_projects', setting will be ignored.",
            )

        if is_private and org_members_cannot_fork_private_repositories and allow_forking:
            context.add_failure(
                FailureType.ERROR,
                f"private {self.get_model_header()} has 'allow_forking' enabled, "
                f"while the organization disables 'members_can_fork_private_repositories'.",
            )

        if self.web_commit_signoff_required is False and org_web_commit_signoff_required:
            context.add_failure(
                FailureType.WARNING,
                f"{self.get_model_header()} has 'web_commit_signoff_required' disabled, while "
                f"the organization requires it, setting will be ignored.",
            )

        if self.immutable_releases_enabled is False and self._org_enforces_immutable_releases(org_settings):
            context.add_failure(
                FailureType.INFO,
                f"{self.get_model_header()} has 'immutable_releases_enabled' disabled, while "
                f"the organization enforces immutable releases for this repository, setting will be ignored.",
            )

        secret_scanning_disabled = self.secret_scanning == "disabled"
        secret_scanning_push_protection_enabled = self.secret_scanning_push_protection == "enabled"
        if secret_scanning_disabled and secret_scanning_push_protection_enabled and self.archived is False:
            context.add_failure(
                FailureType.ERROR,
                f"{self.get_model_header()} has 'secret_scanning' disabled, while "
                f"'secret_scanning_push_protection' is enabled.",
            )

        if is_set_and_valid(self.template_repository) and is_set_and_valid(self.forked_repository):
            context.add_failure(
                FailureType.ERROR,
                f"{self.get_model_header()} has 'template_repository' and 'forked_repository' set at the same time.",
            )

        if is_set_and_present(self.custom_properties):
            defined_properties = associate_by_key(org_settings.custom_properties, lambda x: x.name)
            for k in self.custom_properties:
                if k not in defined_properties:
                    context.add_failure(
                        FailureType.ERROR,
                        f"{self.get_model_header()} defines an unknown custom property with key '{k}'.",
                    )

        if is_set_and_present(self.team_permissions) and isinstance(self.team_permissions, dict):
            for k, v in self.team_permissions.items():
                if v not in self._valid_team_permissions:
                    context.add_failure(
                        FailureType.ERROR,
                        f"invalid permission '{v}' "
                        f"for team '{k}', allowed values are "
                        f"('pull' | 'triage' | 'push' | 'maintain' | 'admin').",
                    )

        if is_set_and_present(self.code_security_configuration):
            organization = cast("GitHubOrganization", parent_object)
            if organization.get_code_security_configuration(self.code_security_configuration) is None:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'code_security_configuration' set to "
                    f"'{self.code_security_configuration}', but no such code security configuration "
                    f"is defined for the organization.",
                )

        for webhook in self.webhooks:
            webhook.validate(context, self)

        if self.archived is True:
            if len(self.branch_protection_rules) > 0:
                context.add_failure(
                    FailureType.INFO,
                    f"{self.get_model_header()} is archived but has branch_protection_rules,"
                    " which are ignored while it stays archived.",
                )

        if self.name.lower() == f"{github_id}.github.io".lower():
            if self.gh_pages_build_type == "disabled":
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has"
                    f" 'gh_pages_build_type' disabled but the repo hosts the organization site and"
                    f" GitHub pages will be enabled automatically.\n"
                    f" Add the following snippet to your repo configuration:\n\n"
                    f'   gh_pages_build_type: "legacy",\n'
                    f'   gh_pages_source_branch: "main",\n'
                    f'   gh_pages_source_path: "/",',
                )

            if len(list(filter(lambda x: x.name == "github-pages", self.environments))) == 0:
                context.add_failure(
                    FailureType.INFO,
                    f"{self.get_model_header(parent_object)} hosts the organization site"
                    f" but no corresponding 'github-pages' environment, please add such an environment.\n"
                    f" Add the following snippet to the repo configuration:\n\n"
                    f"   environments: [\n"
                    f"     orgs.newEnvironment('github-pages') {{\n"
                    f"       branch_policies+: [\n"
                    f'         "{self.default_branch}"\n'
                    f"       ],\n"
                    f'       deployment_branch_policy: "selected",\n'
                    f"     }},\n"
                    f"   ],",
                )
        elif is_set_and_valid(self.gh_pages_build_type):
            if self.gh_pages_build_type not in {"disabled", "legacy", "workflow"}:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'gh_pages_build_type' set to "
                    f"value '{self.gh_pages_build_type}', "
                    f"while only values ['disabled' | 'legacy' | 'workflow'] are allowed.",
                )

            if self.gh_pages_build_type in {"legacy", "workflow"}:
                if len(list(filter(lambda x: x.name == "github-pages", self.environments))) == 0:
                    context.add_failure(
                        FailureType.INFO,
                        f"{self.get_model_header(parent_object)} has"
                        f" 'gh_pages_build_type' with value '{self.gh_pages_build_type}',"
                        f" but no corresponding 'github-pages' environment, please add such an environment.\n"
                        f" Add the following snippet to the repo configuration:\n\n"
                        f"   environments: [\n"
                        f"     orgs.newEnvironment('github-pages') {{\n"
                        f"       branch_policies+: [\n"
                        f'         "{self.default_branch}"\n'
                        f"       ],\n"
                        f'       deployment_branch_policy: "selected",\n'
                        f"     }},\n"
                        f"   ],",
                    )

            if self.gh_pages_build_type == "legacy" and self.gh_pages_source_path not in ["/", "/docs"]:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has"
                    f" 'gh_pages_source_path' with value '{self.gh_pages_source_path}', "
                    f"while only values ['/' | '/docs'] are allowed.",
                )

            if is_set_and_valid(self.gh_pages_visibility):
                if self.gh_pages_visibility not in {"public", "private"}:
                    context.add_failure(
                        FailureType.ERROR,
                        f"{self.get_model_header(parent_object)} has 'gh_pages_visibility' set to "
                        f"value '{self.gh_pages_visibility}', "
                        f"while only values ['public' | 'private'] are allowed.",
                    )

            if self.gh_pages_build_type != "disabled" and is_set_and_valid(self.gh_pages_visibility):
                if self.gh_pages_visibility == "private" and not is_private:
                    context.add_failure(
                        FailureType.ERROR,
                        f"{self.get_model_header(parent_object)} has 'gh_pages_visibility' set to value "
                        f"'{self.gh_pages_visibility}', but this setting is only available for private repositories.",
                    )

                if (
                    self.gh_pages_visibility == "private"
                    and is_private
                    and org_settings.members_can_create_private_pages is not True
                ):
                    context.add_failure(
                        FailureType.ERROR,
                        f"{self.get_model_header(parent_object)} has 'gh_pages_visibility' set, "
                        f"but the organization setting 'members_can_create_private_pages' is disabled.",
                    )

        if self.gh_pages_build_type != "disabled" and is_set_and_present(self.gh_pages_cname):
            if not self._valid_domain_name(self.gh_pages_cname):
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'gh_pages_cname' set to "
                    f"value '{self.gh_pages_cname}', which is not a valid domain name.",
                )
            elif self.gh_pages_cname.lower().endswith(".github.io"):
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'gh_pages_cname' set to "
                    f"value '{self.gh_pages_cname}', but a custom domain can not be a 'github.io' domain.",
                )

        if is_set_and_valid(self.code_scanning_default_query_suite):
            if self.code_scanning_default_query_suite not in {"default", "extended"}:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'code_scanning_default_query_suite' set to "
                    f"value '{self.code_scanning_default_query_suite}', "
                    f"while only values ['default' | 'extended'] are allowed.",
                )

        if is_set_and_valid(self.code_scanning_default_languages):
            for language in self.code_scanning_default_languages:
                if not self._valid_code_scanning_language(language):
                    context.add_failure(
                        FailureType.ERROR,
                        f"{self.get_model_header(parent_object)} has defined an invalid code scanning language"
                        f" '{language}', only values ({self._valid_code_scanning_languages_as_string()}) are allowed.",
                    )

        if is_set_and_present(self.forked_repository):
            m = re.match(r"([\w\-_]+)/([\w\-_]+)", self.forked_repository)

            if m is None:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has"
                    f" 'forked_repository' with value '{self.forked_repository}', which does not match the"
                    f" the required format '<owner>/<repo>'.",
                )

        if is_set_and_valid(self.squash_merge_commit_title):
            if self.squash_merge_commit_title not in {"PR_TITLE", "COMMIT_OR_PR_TITLE"}:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'squash_merge_commit_title' of value "
                    f"'{self.squash_merge_commit_title}', "
                    f"while only values ('PR_TITLE' | 'COMMIT_OR_PR_TITLE') are allowed.",
                )

        if is_set_and_valid(self.squash_merge_commit_message):
            if self.squash_merge_commit_message not in {
                "PR_BODY",
                "COMMIT_MESSAGES",
                "BLANK",
            }:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'squash_merge_commit_message' of value "
                    f"'{self.squash_merge_commit_message}', "
                    f"while only values ('PR_BODY' | 'COMMIT_MESSAGES' | 'BLANK') are allowed.",
                )

        if is_set_and_valid(self.squash_merge_commit_title) and is_set_and_valid(self.squash_merge_commit_message):
            if (
                self.squash_merge_commit_title,
                self.squash_merge_commit_message,
            ) not in [
                ("PR_TITLE", "PR_BODY"),
                ("PR_TITLE", "BLANK"),
                ("PR_TITLE", "COMMIT_MESSAGES"),
                ("COMMIT_OR_PR_TITLE", "COMMIT_MESSAGES"),
            ]:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has ('squash_merge_commit_title', "
                    f"'squash_merge_commit_message') of value "
                    f"('{self.squash_merge_commit_title}', '{self.squash_merge_commit_message}'), "
                    f"while only combinations ('PR_TITLE', 'PR_BODY') | ('PR_TITLE', 'BLANK') | "
                    f"('PR_TITLE', 'COMMIT_MESSAGES') | ('COMMIT_OR_PR_TITLE', 'COMMIT_MESSAGES') are allowed.",
                )

        if is_set_and_valid(self.merge_commit_title):
            if self.merge_commit_title not in {"PR_TITLE", "MERGE_MESSAGE"}:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'merge_commit_title' of value "
                    f"'{self.merge_commit_title}', "
                    f"while only values ('PR_TITLE' | 'MERGE_MESSAGE') are allowed.",
                )

        if is_set_and_valid(self.merge_commit_message):
            if self.merge_commit_message not in {"PR_TITLE", "PR_BODY", "BLANK"}:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has 'merge_commit_message' of value "
                    f"'{self.merge_commit_message}', "
                    f"while only values ('PR_TITLE' | 'PR_BODY' | 'BLANK') are allowed.",
                )

        if is_set_and_valid(self.merge_commit_title) and is_set_and_valid(self.merge_commit_message):
            if (self.merge_commit_title, self.merge_commit_message) not in [
                ("PR_TITLE", "PR_BODY"),
                ("PR_TITLE", "BLANK"),
                ("MERGE_MESSAGE", "PR_TITLE"),
            ]:
                context.add_failure(
                    FailureType.ERROR,
                    f"{self.get_model_header(parent_object)} has ('merge_commit_title', "
                    f"'merge_commit_message') of value "
                    f"('{self.merge_commit_title}', '{self.merge_commit_message}'), "
                    f"while only combinations ('PR_TITLE', 'PR_BODY') | ('PR_TITLE', 'BLANK') | "
                    f"('MERGE_MESSAGE', 'PR_TITLE') are allowed.",
                )

        if is_set_and_present(self.workflows):
            self.workflows.validate(context, self)

        for secret in self.secrets:
            secret.validate(context, self)

        for secret in self.dependabot_secrets:
            secret.validate(context, self)

        for secret in self.codespaces_secrets:
            secret.validate(context, self)

        for variable in self.variables:
            variable.validate(context, self)

        for bpr in self.branch_protection_rules:
            bpr.validate(context, self)

        for rule in self.rulesets:
            rule.validate(context, self)

        for policy in self.actions_policies:
            policy.validate(context, self)

        for env in self.environments:
            env.validate(context, self)

    @staticmethod
    def _valid_topic(topic, search=re.compile(r"[^a-z0-9\-]").search):
        return not bool(search(topic))

    @staticmethod
    def _valid_domain_name(
        domain_name: str,
        match=re.compile(
            r"(?=.{1,253}$)([a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9\-]{0,61}[a-z0-9]", re.IGNORECASE
        ).fullmatch,
    ) -> bool:
        return bool(match(domain_name))

    @classmethod
    def _translate_deprecated_code_scanning_languages(cls, languages: Any) -> Any:
        if not isinstance(languages, list):
            return languages

        translated: list[Any] = []
        for language in languages:
            for translated_language in cls._deprecated_code_scanning_languages.get(language, [language]):
                if translated_language not in translated:
                    translated.append(translated_language)
        return translated

    @classmethod
    def _valid_code_scanning_language(cls, language: str):
        return language in cls._valid_code_scanning_languages

    def _valid_code_scanning_languages_as_string(self) -> str:
        return " | ".join(f'"{x}"' for x in self._valid_code_scanning_languages)

    def include_field_for_diff_computation(self, field: dataclasses.Field) -> bool:
        # private repos don't support security analysis.
        if self.private is True:
            if field.name in self._security_properties or field.name in self._additional_security_properties:
                return False

        if self.gh_pages_build_type == "disabled":
            if field.name in self._gh_pages_properties:
                return False

        if self.gh_pages_build_type == "workflow":
            if field.name in self._gh_pages_legacy_properties:
                return False

        # HTTPS is always enforced for the default github.io domain, it can only be changed for a custom domain
        if self.gh_pages_cname is None and field.name == "gh_pages_https_enforced":
            return False

        if self.code_scanning_default_setup_enabled is False:
            if field.name in self._code_scanning_properties:
                return False

        if self.forked_repository is None and field.name == "fork_default_branch_only":
            return False

        # a repository that does not specify a code security configuration keeps the one attached on GitHub
        if self.code_security_configuration is None and field.name == "code_security_configuration":
            return False

        # do not show certain model_only fields that are not of interest for the user
        if field.name == "aliases" or field.name == "post_process_template_content":
            return False

        return True

    def include_field_for_patch_computation(self, field: dataclasses.Field) -> bool:
        # private repos don't support security analysis.
        if self.private is True:
            if field.name in self._security_properties:
                return False

        if self.gh_pages_build_type == "disabled":
            if field.name in self._gh_pages_properties:
                return False

        if self.gh_pages_build_type == "workflow":
            if field.name in self._gh_pages_legacy_properties:
                return False

        if self.gh_pages_cname is None and field.name == "gh_pages_https_enforced":
            return False

        if self.code_scanning_default_setup_enabled is False:
            if field.name in self._code_scanning_properties:
                return False

        # when generating a patch, capture all the current configuration, even for
        # archived repos, the properties might be used when the repo gets unarchived.
        return True

    def is_key_valid_for_diff_computation(self, key: str, expected_object: Self) -> bool:
        # a repository that is archived or unarchived in this operation is compared in full. A configuration that does
        # not set `archived` keeps the repository archived, as an unset value is not compared.
        # A rename is compared although GitHub rejects it on an archived repository, so that the apply of the
        # configuration that renames it fails. If it were ignored, the webapp, which compares a configuration with the
        # previous one, would take the new name as applied and send later changes to a name that GitHub does not know.
        if self.archived is True and expected_object.archived is not False:
            return key in self._modifiable_fields_in_archived_repos or key == "name"

        return True

    def get_difference_from(self, other: Self) -> dict[str, Change[Any]]:
        diff: dict[str, Change[Any]] = super().get_difference_from(other)

        languages_change = diff.get("code_scanning_default_languages")
        if languages_change is not None:
            languages_change = self._get_code_scanning_languages_change(languages_change)
            if languages_change is None:
                diff.pop("code_scanning_default_languages")
            else:
                diff["code_scanning_default_languages"] = languages_change

        return diff

    @classmethod
    def _get_code_scanning_languages_change(cls, change: Change[Any]) -> Change[Any] | None:
        """
        Returns the change of the code scanning default languages that needs to be applied, if any.

        Default setup analyzes the languages that GitHub detects in the repository and adds the languages
        detected later on, the configured languages are thus the minimum set of languages to analyze:
        - without any configured language, the languages to analyze are left to GitHub
        - languages analyzed in addition to the configured ones are kept

        The change goes from the configured languages that are already analyzed to the configured languages, so
        that it only shows the missing ones. It does not contain the other languages of the current object, which
        is the previous configuration when applying a merged pull request: the languages analyzed on GitHub are
        only kept when the change is applied, see RepoClient._update_code_scanning_config.
        """
        expected_languages = change.to_value
        if not isinstance(expected_languages, list) or len(expected_languages) == 0:
            return None

        current_languages = change.from_value if isinstance(change.from_value, list) else []
        analyzed_languages = {cls._get_code_scanning_analyzed_language(x) for x in current_languages}

        configured_languages = list(dict.fromkeys(expected_languages))
        already_analyzed_languages = [
            x for x in configured_languages if cls._get_code_scanning_analyzed_language(x) in analyzed_languages
        ]

        if len(already_analyzed_languages) == len(configured_languages):
            return None

        return Change(already_analyzed_languages, configured_languages)

    @classmethod
    def _get_code_scanning_analyzed_language(cls, language: str) -> str:
        # CodeQL analyzes JavaScript and TypeScript together, analyzing one of them analyzes both
        return "javascript-typescript" if language in cls._combined_code_scanning_languages else language

    def include_for_live_patch(self, context: LivePatchContext) -> bool:
        import fnmatch

        return fnmatch.fnmatch(self.name, context.repo_filter)

    def get_model_objects(self) -> Iterator[tuple[ModelObject, ModelObject]]:
        for webhook in self.webhooks:
            yield webhook, self
            yield from webhook.get_model_objects()

        for secret in self.secrets:
            yield secret, self
            yield from secret.get_model_objects()

        for secret in self.dependabot_secrets:
            yield secret, self
            yield from secret.get_model_objects()

        for secret in self.codespaces_secrets:
            yield secret, self
            yield from secret.get_model_objects()

        for variable in self.variables:
            yield variable, self
            yield from variable.get_model_objects()

        for bpr in self.branch_protection_rules:
            yield bpr, self
            yield from bpr.get_model_objects()

        for ruleset in self.rulesets:
            yield ruleset, self
            yield from ruleset.get_model_objects()

        for policy in self.actions_policies:
            yield policy, self
            yield from policy.get_model_objects()

        for env in self.environments:
            yield env, self
            yield from env.get_model_objects()

    @classmethod
    def get_mapping_from_model(cls) -> dict[str, Any]:
        mapping = super().get_mapping_from_model()

        mapping.update(
            {
                "code_scanning_default_languages": OptionalS("code_scanning_default_languages", default=UNSET)
                >> F(cls._translate_deprecated_code_scanning_languages),
                "webhooks": OptionalS("webhooks", default=[]) >> Forall(lambda x: RepositoryWebhook.from_model_data(x)),
                "secrets": OptionalS("secrets", default=[]) >> Forall(lambda x: RepositorySecret.from_model_data(x)),
                "dependabot_secrets": OptionalS("dependabot_secrets", default=[])
                >> Forall(lambda x: RepositoryDependabotSecret.from_model_data(x)),
                "codespaces_secrets": OptionalS("codespaces_secrets", default=[])
                >> Forall(lambda x: RepositoryCodespacesSecret.from_model_data(x)),
                "variables": OptionalS("variables", default=[])
                >> Forall(lambda x: RepositoryVariable.from_model_data(x)),
                "branch_protection_rules": OptionalS("branch_protection_rules", default=[])
                >> Forall(lambda x: BranchProtectionRule.from_model_data(x)),
                "rulesets": OptionalS("rulesets", default=[]) >> Forall(lambda x: RepositoryRuleset.from_model_data(x)),
                "actions_policies": OptionalS("actions_policies", default=[])
                >> Forall(lambda x: RepositoryActionsPolicy.from_model_data(x)),
                "environments": OptionalS("environments", default=[])
                >> Forall(lambda x: Environment.from_model_data(x)),
                "workflows": If(
                    OptionalS("workflows", default=None) == K(None),
                    K(UNSET),
                    S("workflows") >> F(lambda x: RepositoryWorkflowSettings.from_model_data(x)),
                ),
            }
        )

        return mapping

    @classmethod
    def get_mapping_from_provider(cls, org_id: str, data: dict[str, Any]) -> dict[str, Any]:
        mapping = super().get_mapping_from_provider(org_id, data)

        def status_to_bool(status):
            if status == "enabled":
                return True
            elif status == "disabled":
                return False
            else:
                return UNSET

        # mapping for gh-pages config
        mapping.update(
            {
                "gh_pages_build_type": OptionalS("gh_pages", "build_type", default="disabled"),
                "gh_pages_source_branch": OptionalS("gh_pages", "source", "branch", default=None),
                "gh_pages_source_path": OptionalS("gh_pages", "source", "path", default=None),
                "gh_pages_visibility": If(
                    OptionalS("gh_pages", "public", default=None) == K(True),
                    K("public"),
                    If(
                        OptionalS("gh_pages", "public", default=None) == K(False),
                        K("private"),
                        K(UNSET),
                    ),
                ),
                "gh_pages_cname": OptionalS("gh_pages", "cname", default=None),
                "gh_pages_https_enforced": OptionalS("gh_pages", "https_enforced", default=UNSET),
            }
        )

        # mapping for code-scanning default config
        mapping.update(
            {
                "code_scanning_default_setup_enabled": If(
                    OptionalS("code_scanning_default_config", "state", default=None) == K("configured"),
                    K(True),
                    K(False),
                ),
                "code_scanning_default_query_suite": OptionalS(
                    "code_scanning_default_config", "query_suite", default=None
                ),
                "code_scanning_default_languages": OptionalS("code_scanning_default_config", "languages", default=None),
            }
        )

        def property_list_to_map(properties):
            output = {}

            for custom_property in properties:
                output[custom_property["property_name"]] = custom_property["value"]

            return output

        def transform_perm(permissions):
            return {team: cls._valid_team_permissions[perm] for team, perm in permissions}

        mapping.update(
            {
                "custom_properties": OptionalS("custom_properties", default={}) >> F(property_list_to_map),
                "team_permissions": OptionalS("team_permissions", default={}) >> F(transform_perm),
                "webhooks": K([]),
                "secrets": K([]),
                "variables": K([]),
                "branch_protection_rules": K([]),
                "rulesets": K([]),
                "actions_policies": K([]),
                "environments": K([]),
                "immutable_releases_enabled": OptionalS("immutable_releases_enabled", default=UNSET),
                "secret_scanning": OptionalS("security_and_analysis", "secret_scanning", "status", default=UNSET),
                "secret_scanning_push_protection": OptionalS(
                    "security_and_analysis",
                    "secret_scanning_push_protection",
                    "status",
                    default=UNSET,
                ),
                "dependabot_security_updates_enabled": OptionalS(
                    "security_and_analysis",
                    "dependabot_security_updates",
                    "status",
                    default=UNSET,
                )
                >> F(status_to_bool),
                "template_repository": OptionalS("template_repository", "full_name", default=None),
            }
        )

        return mapping

    @classmethod
    async def get_mapping_to_provider(
        cls, org_id: str, data: dict[str, Any], provider: GitHubProvider
    ) -> dict[str, Any]:
        mapping = await super().get_mapping_to_provider(org_id, data, provider)

        # add mapping for items that GitHub expects in a nested structure.

        # private repos do not support secret scanning settings, remove them.
        is_private = data.get("private", False)
        if is_private:
            for security_prop in cls._security_properties + cls._additional_security_properties:
                if security_prop in mapping:
                    mapping.pop(security_prop)
        else:
            security_mapping = {}
            for security_prop in cls._security_properties:
                if security_prop in mapping:
                    mapping.pop(security_prop)
                if security_prop in data:
                    if security_prop.endswith("_enabled"):
                        github_security_prop = security_prop.removesuffix("_enabled")
                        security_mapping[github_security_prop] = {
                            "status": If(S(security_prop) == K(True), K("enabled"), K("disabled"))
                        }
                    else:
                        security_mapping[security_prop] = {"status": S(security_prop)}

            if len(security_mapping) > 0:
                mapping.update({"security_and_analysis": security_mapping})

        gh_pages_mapping = {}
        if "gh_pages_build_type" in data:
            mapping.pop("gh_pages_build_type")
            gh_pages_mapping["build_type"] = S("gh_pages_build_type")

        if "gh_pages_visibility" in data:
            mapping.pop("gh_pages_visibility")
            gh_pages_mapping["public"] = If(
                S("gh_pages_visibility") == K("public"),
                K(True),
                K(False),
            )

        gh_pages_build_type = data.get("gh_pages_build_type")

        if gh_pages_build_type is None or gh_pages_build_type == "legacy":
            gh_pages_legacy_mapping = {}
            for source_prop in ["gh_pages_source_branch", "gh_pages_source_path"]:
                if source_prop in data:
                    mapping.pop(source_prop)
                    key = source_prop.rsplit("_")[-1]
                    gh_pages_legacy_mapping[key] = S(source_prop)

            if len(gh_pages_legacy_mapping) > 0:
                gh_pages_mapping["source"] = gh_pages_legacy_mapping

        for domain_prop in cls._gh_pages_domain_properties:
            if domain_prop in data:
                mapping.pop(domain_prop)
                gh_pages_mapping[domain_prop.removeprefix("gh_pages_")] = S(domain_prop)

        # HTTPS enforcement can not be changed when using the default github.io domain
        if data.get("gh_pages_cname", UNSET) is None:
            gh_pages_mapping.pop("https_enforced", None)

        if len(gh_pages_mapping) > 0:
            mapping["gh_pages"] = gh_pages_mapping

        for prop in [
            "gh_pages_source_branch",
            "gh_pages_source_path",
            "gh_pages_visibility",
            *cls._gh_pages_domain_properties,
        ]:
            if prop in mapping:
                mapping.pop(prop)

        # code scanning default setup
        code_scanning_mapping = {}
        if "code_scanning_default_setup_enabled" in data:
            mapping.pop("code_scanning_default_setup_enabled")
            code_scanning_enabled = data.get("code_scanning_default_setup_enabled")
            code_scanning_mapping["state"] = K("configured") if code_scanning_enabled is True else K("not-configured")

        if "code_scanning_default_query_suite" in data:
            mapping.pop("code_scanning_default_query_suite")
            code_scanning_mapping["query_suite"] = S("code_scanning_default_query_suite")

        if "code_scanning_default_languages" in data:
            mapping.pop("code_scanning_default_languages")
            # without any configured language, GitHub analyzes the languages it detects in the repository
            languages = data["code_scanning_default_languages"]
            if is_set_and_valid(languages) and len(languages) > 0:
                code_scanning_mapping["languages"] = S("code_scanning_default_languages")

        if len(code_scanning_mapping) > 0:
            mapping["code_scanning_default_config"] = code_scanning_mapping

        # custom properties
        def property_map_to_list(properties):
            output = []

            for k, v in properties.items():
                output.append({"property_name": k, "value": v})

            return output

        if "custom_properties" in data:
            mapping.update({"custom_properties": S("custom_properties") >> F(property_map_to_list)})

        # code security configurations are attached with a separate request
        mapping.pop("code_security_configuration", None)

        # team permissions are granted through the teams API, not by updating the repository. Sending them
        # would also make a change of only the team permissions of an archived repository fail, as GitHub
        # rejects any update of the settings of an archived repository.
        mapping.pop("team_permissions", None)

        return mapping

    def resolve_secrets(self, secret_resolver: Callable[[str], str]) -> None:
        for webhook in self.webhooks:
            webhook.resolve_secrets(secret_resolver)

        for secret in self.secrets:
            secret.resolve_secrets(secret_resolver)

        for secret in self.dependabot_secrets:
            secret.resolve_secrets(secret_resolver)

        for secret in self.codespaces_secrets:
            secret.resolve_secrets(secret_resolver)

        for env in self.environments:
            env.resolve_secrets(secret_resolver)

    def copy_secrets(self, other_object: ModelObject) -> None:
        for webhook in self.webhooks:
            other_repo = cast("Repository", other_object)
            other_webhook = other_repo.get_webhook(webhook.url)
            if other_webhook is not None:
                webhook.copy_secrets(other_webhook)

        for secret in self.secrets:
            other_repo = cast("Repository", other_object)
            other_secret = other_repo.get_secret(secret.name)
            if other_secret is not None:
                secret.copy_secrets(other_secret)

        for secret in self.dependabot_secrets:
            other_repo = cast("Repository", other_object)
            other_secret = other_repo.get_dependabot_secret(secret.name)
            if other_secret is not None:
                secret.copy_secrets(other_secret)

        for secret in self.codespaces_secrets:
            other_repo = cast("Repository", other_object)
            other_secret = other_repo.get_codespaces_secret(secret.name)
            if other_secret is not None:
                secret.copy_secrets(other_secret)

        for env in self.environments:
            other_repo = cast("Repository", other_object)
            other_env = other_repo.get_environment(env.name)
            if other_env is not None:
                env.copy_secrets(other_env)

    def get_jsonnet_template_function(self, jsonnet_config: JsonnetConfig, extend: bool) -> str | None:
        return f"orgs.{jsonnet_config.extend_repo}" if extend else f"orgs.{jsonnet_config.create_repo}"

    def to_jsonnet(
        self,
        printer: IndentingPrinter,
        jsonnet_config: JsonnetConfig,
        context: PatchContext,
        extend: bool,
        default_object: ModelObject,
    ) -> None:
        coerced_repo = self.coerce_from_org_settings(cast("OrganizationSettings", context.org_settings), for_patch=True)
        patch = coerced_repo.get_patch_to(default_object)

        has_webhooks = len(self.webhooks) > 0
        has_secrets = len(self.secrets) > 0
        has_dependabot_secrets = len(self.dependabot_secrets) > 0
        has_codespaces_secrets = len(self.codespaces_secrets) > 0
        has_variables = len(self.variables) > 0
        has_branch_protection_rules = len(self.branch_protection_rules) > 0
        has_rulesets = len(self.rulesets) > 0
        has_actions_policies = len(self.actions_policies) > 0
        has_environments = len(self.environments) > 0

        if "name" in patch:
            patch.pop("name")

        if "workflows" in patch and patch.get("workflows") is not None:
            patch.pop("workflows")

        # FIXME: take webhooks, branch protection rules and environments into account once
        #        it is supported for repos that get extended.
        has_changes = len(patch) > 0
        if extend and has_changes is False:
            return

        function = self.get_jsonnet_template_function(jsonnet_config, extend)
        printer.print(f"{function}('{self.name}')")

        write_patch_object_as_json(patch, printer, close_object=False)

        if is_set_and_present(self.workflows):
            default_workflow_settings = cast("Repository", default_object).workflows

            if is_set_and_present(default_workflow_settings):
                coerced_settings = self.workflows.coerce_from_org_settings(
                    self, cast("OrganizationSettings", context.org_settings).workflows
                )
                patch = coerced_settings.get_patch_to(default_workflow_settings)
                if len(patch) > 0:
                    printer.print("workflows+:")
                    coerced_settings.to_jsonnet(
                        printer,
                        jsonnet_config,
                        context,
                        True,
                        default_workflow_settings,
                    )

        # FIXME: support overriding webhooks for repos coming from the default configuration.
        if has_webhooks and not extend:
            default_repo_webhook = RepositoryWebhook.from_model_data(jsonnet_config.default_repo_webhook_config)

            printer.println("webhooks: [")
            printer.level_up()

            for webhook in self.webhooks:
                webhook.to_jsonnet(printer, jsonnet_config, context, False, default_repo_webhook)

            printer.level_down()
            printer.println("],")

        # FIXME: support overriding secrets for repos coming from the default configuration.
        if has_secrets and not extend:
            default_repo_secret = RepositorySecret.from_model_data(jsonnet_config.default_repo_secret_config)

            printer.println("secrets: [")
            printer.level_up()

            for secret in self.secrets:
                secret.to_jsonnet(printer, jsonnet_config, context, False, default_repo_secret)

            printer.level_down()
            printer.println("],")

        if has_dependabot_secrets and not extend:
            default_dependabot_secret = RepositoryDependabotSecret.from_model_data(
                jsonnet_config.default_repo_dependabot_secret_config
            )

            printer.println("dependabot_secrets: [")
            printer.level_up()

            for secret in self.dependabot_secrets:
                secret.to_jsonnet(printer, jsonnet_config, context, False, default_dependabot_secret)

            printer.level_down()
            printer.println("],")

        if has_codespaces_secrets and not extend:
            default_codespaces_secret = RepositoryCodespacesSecret.from_model_data(
                jsonnet_config.default_repo_codespaces_secret_config
            )

            printer.println("codespaces_secrets: [")
            printer.level_up()

            for secret in self.codespaces_secrets:
                secret.to_jsonnet(printer, jsonnet_config, context, False, default_codespaces_secret)

            printer.level_down()
            printer.println("],")

        # FIXME: support overriding variables for repos coming from the default configuration.
        if has_variables and not extend:
            default_repo_variable = RepositoryVariable.from_model_data(jsonnet_config.default_repo_variable_config)

            printer.println("variables: [")
            printer.level_up()

            for variable in self.variables:
                variable.to_jsonnet(printer, jsonnet_config, context, False, default_repo_variable)

            printer.level_down()
            printer.println("],")

        # FIXME: support overriding branch protection rules for repos coming from
        #        the default configuration.
        if has_branch_protection_rules and not extend:
            default_bpr = BranchProtectionRule.from_model_data(jsonnet_config.default_branch_protection_rule_config)

            printer.println("branch_protection_rules: [")
            printer.level_up()

            for rule in self.branch_protection_rules:
                rule.to_jsonnet(printer, jsonnet_config, context, False, default_bpr)

            printer.level_down()
            printer.println("],")

        # FIXME: support overriding rulesets for repos coming from the default configuration.
        if has_rulesets and not extend:
            default_ruleset = RepositoryRuleset.from_model_data(jsonnet_config.default_repo_ruleset_config)

            printer.println("rulesets: [")
            printer.level_up()

            for ruleset in self.rulesets:
                ruleset.to_jsonnet(printer, jsonnet_config, context, False, default_ruleset)

            printer.level_down()
            printer.println("],")

        # as for rulesets, the actions policies of repos coming from the default configuration are not overridden
        if has_actions_policies and not extend:
            default_policy = RepositoryActionsPolicy.from_model_data(jsonnet_config.default_repo_actions_policy_config)

            printer.println("actions_policies: [")
            printer.level_up()

            for policy in self.actions_policies:
                policy.to_jsonnet(printer, jsonnet_config, context, False, default_policy)

            printer.level_down()
            printer.println("],")

        # FIXME: support overriding environments for repos coming from
        #        the default configuration.
        if has_environments and not extend:
            default_environment = Environment.from_model_data(jsonnet_config.default_environment_config)

            printer.println("environments: [")
            printer.level_up()

            for env in self.environments:
                env.to_jsonnet(printer, jsonnet_config, context, False, default_environment)

            printer.level_down()
            printer.println("],")

        # close the repo object
        printer.level_down()
        printer.println("},")

    @classmethod
    def generate_live_patch(
        cls,
        expected_object: Repository | None,
        current_object: Repository | None,
        parent_object: ModelObject | None,
        context: LivePatchContext,
        handler: LivePatchHandler,
    ) -> None:
        if expected_object is None:
            current_object = unwrap(current_object)
            handler(LivePatch.of_deletion(current_object, parent_object, current_object.apply_live_patch))
            return

        expected_object = unwrap(expected_object)

        expected_org_settings = cast("OrganizationSettings", context.expected_org_settings)
        coerced_object = expected_object.coerce_from_org_settings(expected_org_settings)
        # also coerce the workflow settings if present
        if is_set_and_present(coerced_object.workflows) and is_set_and_present(expected_org_settings.workflows):
            coerced_object.workflows = coerced_object.workflows.coerce_from_org_settings(
                coerced_object, expected_org_settings.workflows
            )

        cls._unset_properties_of_attached_code_security_configuration(coerced_object, current_object, context)
        coerced_object.licensed_code_security_configuration = cls._is_licensed_code_security_configuration(
            coerced_object, expected_org_settings, context
        )

        changes_object_to_readonly = False

        if current_object is None:
            handler(LivePatch.of_addition(coerced_object, parent_object, coerced_object.apply_live_patch))
        else:
            raw_current_object = current_object
            if context.current_org_settings is not None:
                current_org_settings = cast("OrganizationSettings", context.current_org_settings)
                current_object = current_object.coerce_from_org_settings(current_org_settings)

            modified_repo: dict[str, Change[Any]] = {
                **cls._get_changes_of_released_code_security_settings(coerced_object, current_object, context),
                **coerced_object.get_difference_from(current_object),
            }

            is_archived = cast("Repository", coerced_object).archived
            if is_archived is False and "web_commit_signoff_required" in context.modified_org_settings:
                change = context.modified_org_settings["web_commit_signoff_required"]
                if change.to_value is False:
                    web_commit_signoff_required = cast("Repository", coerced_object).web_commit_signoff_required
                    modified_repo["web_commit_signoff_required"] = Change(
                        web_commit_signoff_required, web_commit_signoff_required
                    )

            if "custom_properties" in modified_repo:
                change = modified_repo["custom_properties"]
                from_value = change.from_value
                to_value = change.to_value

                if not isinstance(from_value, dict) or not isinstance(to_value, dict) or change.to_value is None:
                    raise RuntimeError(f"unexpected change '{change}'")

                for k in from_value:
                    if k not in to_value:
                        change.to_value[k] = None

            if (
                context.current_org_settings is not None
                and raw_current_object._org_enforces_immutable_releases(
                    cast("OrganizationSettings", context.current_org_settings)
                )
                and not expected_object._org_enforces_immutable_releases(expected_org_settings)
                and is_set_and_valid(raw_current_object.immutable_releases_enabled)
                and is_set_and_valid(coerced_object.immutable_releases_enabled)
            ):
                modified_repo["immutable_releases_enabled"] = Change(
                    raw_current_object.immutable_releases_enabled,
                    coerced_object.immutable_releases_enabled,
                )

            if len(modified_repo) > 0:
                if "archived" in modified_repo:
                    change = modified_repo["archived"]
                    from_value = change.from_value
                    to_value = change.to_value
                    changes_object_to_readonly = from_value is False and to_value is True

                handler(
                    LivePatch.of_changes(
                        coerced_object,
                        current_object,
                        modified_repo,
                        parent_object,
                        False,
                        coerced_object.apply_live_patch,
                        changes_object_to_readonly,
                    )
                )

        # while the repository stays archived, only the changes of nested resources that GitHub accepts are passed on.
        # A repository that is archived in this operation is archived last, after the changes of its nested resources,
        # and a new repository is created unarchived. An archived repository stays archived unless the configuration
        # sets `archived: false` (an unset value is not compared) and the patch of the repository is applied, which it
        # is not if only deletions are applied. A new repository created from a template or as a fork is archived while
        # it is created, as its settings are applied right after, so it counts as staying archived.
        if current_object is None:
            stays_archived = coerced_object.archived is True and (
                is_set_and_present(coerced_object.template_repository)
                or is_set_and_present(coerced_object.forked_repository)
            )
        else:
            stays_archived = current_object.archived is True and (
                context.only_deletions or coerced_object.archived is not False
            )

        # the repository that nested resources belong to once the patches are applied, or its current state if only
        # deletions are applied or if it stays archived, e.g. a repository that is renamed keeps its current name, as
        # GitHub does not rename an archived repository
        children_parent = (
            current_object
            if (context.only_deletions or stays_archived) and current_object is not None
            else coerced_object
        )

        def accepted_patches_only(accepted_patch_types: set[LivePatchType]) -> LivePatchHandler:
            def filtered_handler(patch: LivePatch) -> None:
                if patch.patch_type in accepted_patch_types:
                    handler(patch)

            return filtered_handler

        nested_models: list[tuple[str, type[ModelObject]]] = [
            ("webhooks", RepositoryWebhook),
            ("secrets", RepositorySecret),
            ("dependabot_secrets", RepositoryDependabotSecret),
            ("codespaces_secrets", RepositoryCodespacesSecret),
            ("variables", RepositoryVariable),
            ("environments", Environment),
            ("branch_protection_rules", BranchProtectionRule),
            ("rulesets", RepositoryRuleset),
            ("actions_policies", RepositoryActionsPolicy),
        ]

        for field_name, nested_model in nested_models:
            nested_handler = handler
            if stays_archived:
                nested_handler = accepted_patches_only(
                    cls._modifiable_nested_models_in_archived_repos.get(field_name, set())
                )

            nested_model.generate_live_patch_of_list(
                getattr(coerced_object, field_name),
                getattr(current_object, field_name) if current_object is not None else [],
                children_parent,
                context,
                nested_handler,
            )

    @staticmethod
    async def _attach_code_security_configuration(
        provider: GitHubProvider, org_id: str, patch: LivePatch[Repository], github_settings: dict[str, Any]
    ) -> None:
        """
        Attaches the code security configuration of a changed repository before the settings it does not set are
        applied, as the configuration currently attached might prevent changing them. A repository that is
        unarchived is unarchived first, the other settings are applied afterwards.
        """
        expected_object = unwrap(patch.expected_object)
        configuration = expected_object.code_security_configuration
        if "code_security_configuration" not in unwrap(patch.changes) or not is_set_and_present(configuration):
            return

        # the repository is attached with its current name, it is renamed afterwards
        repo_name = unwrap(patch.current_object).name
        if github_settings.get("archived") is False:
            await provider.update_repo(org_id, repo_name, {"archived": github_settings.pop("archived")})

        await provider.attach_org_code_security_configuration(org_id, configuration, [repo_name])

    @classmethod
    def _unset_properties_of_attached_code_security_configuration(
        cls, expected_object: Repository, current_object: Repository | None, context: LivePatchContext
    ) -> None:
        """
        The settings that the code security configuration attached to the repository sets are not managed
        on the repository, otherwise both would set them, and changing them might detach the configuration.
        """
        plan = context.code_security_configuration_plan
        configuration = (
            cls._get_planned_code_security_configuration(expected_object, current_object, plan)
            if plan is not None
            else None
        )
        if configuration is not None:
            for key in configuration.get_controlled_repository_properties():
                setattr(expected_object, key, UNSET)

    @classmethod
    def _get_changes_of_released_code_security_settings(
        cls, expected_object: Repository, current_object: Repository, context: LivePatchContext
    ) -> dict[str, Change[Any]]:
        """
        Returns the changes of the settings that the code security configuration currently attached to the
        repository sets, but the planned one does not, if their current values are not known, e.g. if the current
        organization is loaded from a file, as the configuration might have set them to other values on GitHub.
        """
        plan = context.code_security_configuration_plan
        if plan is None or not plan.update_released_settings:
            return {}

        current_configuration = plan.get_current_attached_configuration(current_object.name)
        if current_configuration is None:
            return {}

        planned_configuration = cls._get_planned_code_security_configuration(expected_object, current_object, plan)
        released_keys = current_configuration.get_controlled_repository_properties() - (
            planned_configuration.get_controlled_repository_properties() if planned_configuration is not None else set()
        )

        return {
            key: Change(current_object.__getattribute__(key), expected_object.__getattribute__(key))
            for key in expected_object.keys(for_diff=True)
            if key in released_keys and current_object.is_key_valid_for_diff_computation(key, expected_object)
        }

    @staticmethod
    def _is_licensed_code_security_configuration(
        expected_object: Repository, expected_org_settings: OrganizationSettings, context: LivePatchContext
    ) -> bool | None:
        """
        Returns whether the code security configuration the repository specifies enables a licensed product,
        which cannot be purchased for an organization with free plan, None if not known.
        """
        plan = context.code_security_configuration_plan
        name = expected_object.code_security_configuration
        configuration = plan.managed_configurations.get(name) if plan is not None and is_set_and_present(name) else None
        if configuration is None:
            return None

        return expected_org_settings.plan != "free" and configuration.enables_licensed_products()

    @staticmethod
    def _get_planned_code_security_configuration(
        expected_object: Repository, current_object: Repository | None, plan: CodeSecurityConfigurationPlan
    ) -> OrganizationCodeSecurityConfiguration | None:
        """
        Returns the code security configuration that is attached to the repository once the patch is applied:
        the one specified by the repository, otherwise the one currently attached, which might not be managed,
        or for a new repository, the default configuration of the organization for its visibility.
        """
        name = expected_object.code_security_configuration
        if is_set_and_present(name):
            return plan.managed_configurations.get(name)

        if current_object is not None:
            return plan.get_planned_attached_configuration(current_object.name)

        return plan.get_default_configuration(expected_object.private is True)

    @staticmethod
    def _include_squash_merge_patch_required_properties(
        patch: LivePatch[Repository],
    ) -> LivePatch[Repository]:
        """
        Ensure that the squash_merge_commit_title and squash_merge_commit_message are set when
        the patch contains squash merge change.
        """
        if patch.changes:
            squash_merge_commit_title_present = "squash_merge_commit_title" in patch.changes
            squash_merge_commit_message_present = "squash_merge_commit_message" in patch.changes

            if squash_merge_commit_title_present and not squash_merge_commit_message_present:
                squash_merge_commit_message = cast("Repository", patch.current_object).squash_merge_commit_message
                patch.changes["squash_merge_commit_message"] = Change(
                    squash_merge_commit_message, squash_merge_commit_message
                )

            if squash_merge_commit_message_present and not squash_merge_commit_title_present:
                squash_merge_commit_title = cast("Repository", patch.current_object).squash_merge_commit_title
                patch.changes["squash_merge_commit_title"] = Change(
                    squash_merge_commit_title, squash_merge_commit_title
                )

        return patch

    @staticmethod
    def _include_gh_pages_patch_required_properties(
        patch: LivePatch[Repository],
    ) -> LivePatch[Repository]:
        """
        Ensure that the gh_pages_source_branch and gh_pages_source_path are set when
        the patch contains gh_pages change.

        When the custom domain changes, GitHub has to issue a new certificate and might reset
        the HTTPS enforcement, so the gh_pages_https_enforced setting is applied again.
        """
        if patch.changes:
            gh_pages_source_branch_present = "gh_pages_source_branch" in patch.changes
            gh_pages_source_path_present = "gh_pages_source_path" in patch.changes

            if gh_pages_source_path_present and not gh_pages_source_branch_present:
                gh_pages_source_branch = cast("Repository", patch.current_object).gh_pages_source_branch
                patch.changes["gh_pages_source_branch"] = Change(gh_pages_source_branch, gh_pages_source_branch)

            if gh_pages_source_branch_present and not gh_pages_source_path_present:
                gh_pages_source_path = cast("Repository", patch.current_object).gh_pages_source_path
                patch.changes["gh_pages_source_path"] = Change(gh_pages_source_path, gh_pages_source_path)

            if "gh_pages_cname" in patch.changes and "gh_pages_https_enforced" not in patch.changes:
                expected_object = cast("Repository", patch.expected_object)
                if is_set_and_present(expected_object.gh_pages_cname) and is_set_and_valid(
                    expected_object.gh_pages_https_enforced
                ):
                    gh_pages_https_enforced = cast("Repository", patch.current_object).gh_pages_https_enforced
                    patch.changes["gh_pages_https_enforced"] = Change(
                        gh_pages_https_enforced, expected_object.gh_pages_https_enforced
                    )

        return patch

    @classmethod
    def _calculate_team_permissions(
        cls, patch: LivePatch[Repository]
    ) -> tuple[list[str], dict[str, str], dict[str, str]]:
        """
        Computes the differences between the current and desired team permissions
        for a repository based on the provided patch object.

        The patch contains two dictionaries for team_permissions:
            - 'from_perms': the current team-permission mapping in the system
            - 'to_perms':   the desired target mapping

        By comparing these two states, the function determines three categories
        of changes that must be applied:

        Returns:
            deletes (list[str]):
                A list of team names that exist in the current state but not in
                the target state. These teams must have their permissions removed.

            updates (dict[str, str]):
                A mapping of team names to new permissions for teams that exist
                in both states but whose permission value has changed.

            adds (dict[str, str]):
                A mapping of team names to permissions for teams that appear only
                in the target state and therefore must be newly assigned.
        """

        changes = patch.changes
        # No changes exist, so there is no "from" state.
        # All permissions in expected_object.team_permissions must be added.
        if changes is None:
            expected = getattr(patch.expected_object, "team_permissions", None)
            if isinstance(expected, dict):
                return [], {}, dict(expected)  # only adds
            return [], {}, {}

        # Normal diff-based update
        tp_change = changes.get("team_permissions")
        if tp_change is None:
            return [], {}, {}

        from_value = tp_change.from_value
        to_value = tp_change.to_value

        if not isinstance(from_value, dict) or not isinstance(to_value, dict):
            return [], {}, {}

        # Now mypy knows these are dictionaries
        from_perms: dict[str, str] = from_value
        to_perms: dict[str, str] = to_value

        deletes: list[str] = []
        updates: dict[str, str] = {}
        adds: dict[str, str] = {}

        # Keys only in "from": delete
        deletes = list(from_perms.keys() - to_perms.keys())

        # Keys in both: update if permission changed
        for team in from_perms.keys() & to_perms.keys():
            if from_perms[team] != to_perms[team]:
                updates[team] = to_perms[team]

        # Keys only in "to": add
        for team in to_perms.keys() - from_perms.keys():
            adds[team] = to_perms[team]

        return deletes, updates, adds

    @classmethod
    async def _apply_team_permission_changes(
        cls,
        provider,
        org_id: str,
        repo_name: str,
        patch: LivePatch[Repository],
    ) -> None:
        """
        Applies the calculated team-permission changes (delete, update, add) to the
        given repository.
        """

        deletes, updates, adds = cls._calculate_team_permissions(patch)

        for team in deletes:
            await provider.delete_team_permission(org_id, repo_name, team)

        for team, perm in updates.items():
            await provider.update_team_permission(org_id, repo_name, team, perm)

        for team, perm in adds.items():
            await provider.add_team_permission(org_id, repo_name, team, perm)

    @classmethod
    async def apply_live_patch(
        cls,
        patch: LivePatch[Repository],
        org_id: str,
        provider: GitHubProvider,
    ) -> None:
        match patch.patch_type:
            case LivePatchType.ADD:
                expected_object = unwrap(patch.expected_object)
                # the code security configuration is attached before the settings of the repository are applied,
                # as the default configuration attached to the new repository might prevent changing them
                await provider.add_repo(
                    org_id,
                    await expected_object.to_provider_data(org_id, provider),
                    expected_object.template_repository,
                    expected_object.post_process_template_content,
                    expected_object.forked_repository,
                    expected_object.fork_default_branch_only,
                    expected_object.auto_init,
                    code_security_configuration=(
                        expected_object.code_security_configuration
                        if is_set_and_present(expected_object.code_security_configuration)
                        else None
                    ),
                )

                if is_set_and_present(expected_object.workflows):
                    workflow_data = expected_object.workflows.to_model_dict(for_diff=True)
                    await provider.update_repo_workflow_settings(
                        org_id,
                        expected_object.name,
                        await expected_object.workflows.dict_to_provider_data(org_id, workflow_data, provider),
                        is_private=expected_object.private is True,
                    )

                # Team permissions are defined on the repository but originate from the team side.
                # A newly created repository always starts without any team permissions, even if
                # the desired state already specifies them. After creation we therefore reconcile
                # the permissions explicitly: remove teams that should not have access, update
                # teams whose permission differs, and add teams that should be granted access.
                # All three cases are kept to maintain a consistent reconciliation flow and to
                # safely handle any unexpected initial state.
                await cls._apply_team_permission_changes(provider, org_id, expected_object.name, patch)

            case LivePatchType.REMOVE:
                await provider.delete_repo(org_id, unwrap(patch.current_object).name)

            case LivePatchType.CHANGE:
                # e.g. a code security configuration that the settings of the repository depend on is not applied
                skipped_reason = provider.get_skipped_repository_reason(org_id, unwrap(patch.current_object).name)
                if skipped_reason is not None:
                    raise RuntimeError(f"skipped the patch of the repository, {skipped_reason}")

                # TODO: move the cls._ to a LivePatch get_changes method
                cls._include_squash_merge_patch_required_properties(patch)
                cls._include_gh_pages_patch_required_properties(patch)
                expected_object = unwrap(patch.expected_object)
                github_settings = await cls.changes_to_provider(org_id, unwrap(patch.changes), provider)

                await cls._attach_code_security_configuration(provider, org_id, patch, github_settings)

                if "workflows" in github_settings:
                    github_settings.pop("workflows")
                    update_workflows = True
                else:
                    update_workflows = False

                await provider.update_repo(org_id, unwrap(patch.current_object).name, github_settings)

                if update_workflows is True:
                    data = unwrap(patch.expected_object).workflows.to_model_dict(for_diff=True)
                    github_data = await RepositoryWorkflowSettings.dict_to_provider_data(org_id, data, provider)

                    await provider.update_repo_workflow_settings(
                        org_id,
                        expected_object.name,
                        github_data,
                        is_private=expected_object.private is True,
                    )

                # Team permissions sit at the intersection of repositories and teams.
                # A change in `team_permissions` can represent three different operations:
                # - removing a team's permission (delete)
                # - modifying an existing permission (update)
                # - assigning a new permission (add)
                # The patch is therefore decomposed into these three categories and applied here.
                await cls._apply_team_permission_changes(provider, org_id, expected_object.name, patch)
