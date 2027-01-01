#  *******************************************************************************
#  Copyright (c) 2023-2025 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from __future__ import annotations

import abc
import dataclasses
from typing import TYPE_CHECKING, Any, ClassVar

from jsonbender import OptionalS, S  # type: ignore

from otterdog.models import CostPolicy, EmbeddedModelObject, FailureType, PatchContext, ValidationContext
from otterdog.utils import (
    UNSET,
    Change,
    IndentingPrinter,
    escape_value,
    is_set_and_valid,
    write_patch_object_as_json,
)

if TYPE_CHECKING:
    from otterdog.jsonnet import JsonnetConfig
    from otterdog.providers.github import GitHubProvider

_FORK_PR_APPROVAL_POLICIES = {
    "first_time_contributors_new_to_github",
    "first_time_contributors",
    "all_external_contributors",
}


@dataclasses.dataclass
class WorkflowSettings(EmbeddedModelObject, abc.ABC):
    """
    Represents workflow settings on organizational / repository level.
    """

    allowed_actions: str
    allow_github_owned_actions: bool
    allow_verified_creator_actions: bool
    allow_action_patterns: list[str]
    default_workflow_permissions: str
    actions_can_approve_pull_request_reviews: bool
    fork_pr_approval_policy: str
    """
    The policy that controls when fork PR workflows require approval from a maintainer.

    Can be one of: first_time_contributors_new_to_github, first_time_contributors,
    all_external_contributors

    See "approval_policy" parameter in "fork-pr-contributor-approval" endpoint
    in https://docs.github.com/en/rest/actions/permissions?apiVersion=2022-11-28
    """

    max_cache_size_gb: int
    """
    ``max_cache_size_gb`` controls the maximum total GitHub Actions cache size
    for the relevant repository or organization.

    Cache-size changes are marked as cost-related so pull-request validation can
    require designated review and prevent automatic merging.
    """

    sha_pinning_required: bool
    """
    Whether actions must be pinned to a full-length commit SHA to run.

    See "sha_pinning_required" parameter in the "Set GitHub Actions permissions" endpoints
    in https://docs.github.com/en/rest/actions/permissions
    """

    _selected_action_properties: ClassVar[list[str]] = [
        "allow_github_owned_actions",
        "allow_verified_creator_actions",
        "allow_action_patterns",
    ]

    _allowed_actions_level: ClassVar[dict[str, int]] = {
        "all": 1,
        "selected": 2,
        "local_only": 3,
    }

    # Keep billing-affecting settings centralized so both full-object and
    # change-level cost checks use the same definition.
    _cost_related_properties: ClassVar[set[str]] = {"max_cache_size_gb"}

    def is_cost_related(self, cost_policy: CostPolicy) -> bool:
        """Return whether this settings object contains a cache size exceeding the free limit of the cost policy."""
        max_cache_size_gb = self.max_cache_size_gb
        return is_set_and_valid(max_cache_size_gb) and max_cache_size_gb > cost_policy.free_max_cache_size_gb

    def changes_are_cost_related(self, changes: dict[str, Change]) -> bool:
        """Return whether the supplied settings changes can affect costs."""
        return any(key in changes for key in self._cost_related_properties)

    @classmethod
    def get_allowed_actions_level(cls, allowed_actions: str) -> int:
        if is_set_and_valid(allowed_actions):
            return cls._allowed_actions_level[allowed_actions]
        else:
            return 0

    def are_actions_more_restricted(self, repo_allowed_actions: str) -> bool:
        if is_set_and_valid(self.allowed_actions):
            org_level = WorkflowSettings.get_allowed_actions_level(self.allowed_actions)
            repo_level = WorkflowSettings.get_allowed_actions_level(repo_allowed_actions)
            return org_level > repo_level
        return False

    def are_actions_more_or_equally_restricted(self, repo_allowed_actions: str) -> bool:
        if is_set_and_valid(self.allowed_actions):
            org_level = WorkflowSettings.get_allowed_actions_level(self.allowed_actions)
            repo_level = WorkflowSettings.get_allowed_actions_level(repo_allowed_actions)
            return org_level >= repo_level
        return False

    def validate(self, context: ValidationContext, parent_object: Any) -> None:
        if is_set_and_valid(self.allowed_actions):
            if self.allowed_actions not in {"all", "local_only", "selected"}:
                context.add_failure(
                    FailureType.ERROR,
                    f"{parent_object.get_model_header()} has 'workflows.allowed_actions' of value "
                    f"'{self.allowed_actions}', "
                    f"while only values ('all' | 'local_only' | 'selected') are allowed.",
                )

            if self.allowed_actions != "selected" and len(self.allow_action_patterns) > 0:
                context.add_failure(
                    FailureType.WARNING,
                    f"{parent_object.get_model_header()} has 'workflows.allowed_actions' set to "
                    f"'{self.allowed_actions}', "
                    f"but 'allow_action_patterns' is set to '{escape_value(str(self.allow_action_patterns))}', "
                    f"setting will be ignored.",
                )

        if is_set_and_valid(self.default_workflow_permissions):
            if self.default_workflow_permissions not in {"read", "write"}:
                context.add_failure(
                    FailureType.ERROR,
                    f"{parent_object.get_model_header()} has 'workflows.default_workflow_permissions' "
                    f"of value '{self.default_workflow_permissions}', "
                    f"while only values ('read' | 'write') are allowed.",
                )

        if is_set_and_valid(self.fork_pr_approval_policy):
            if self.fork_pr_approval_policy not in _FORK_PR_APPROVAL_POLICIES:
                context.add_failure(
                    FailureType.ERROR,
                    f"{parent_object.get_model_header()} has 'workflows.fork_pr_approval_policy' "
                    f"of value '{self.fork_pr_approval_policy}', "
                    f"while only values {_FORK_PR_APPROVAL_POLICIES} are allowed.",
                )

    def include_field_for_diff_computation(self, field: dataclasses.Field) -> bool:
        if is_set_and_valid(self.allowed_actions) and self.allowed_actions in ["all", "local_only"]:
            if field.name in self._selected_action_properties:
                return False

        return True

    def include_field_for_patch_computation(self, field: dataclasses.Field) -> bool:
        if field.name in self._selected_action_properties:
            if self.__getattribute__(field.name) is None:
                return False

        return True

    @classmethod
    def get_mapping_from_provider(cls, org_id: str, data: dict[str, Any]) -> dict[str, Any]:
        mapping = super().get_mapping_from_provider(org_id, data)
        mapping.update(
            {
                "allow_github_owned_actions": OptionalS("github_owned_allowed", default=None),
                "allow_verified_creator_actions": OptionalS("verified_allowed", default=None),
                "allow_action_patterns": OptionalS("patterns_allowed", default=[]),
                "actions_can_approve_pull_request_reviews": OptionalS(
                    "can_approve_pull_request_reviews", default=UNSET
                ),
                "fork_pr_approval_policy": OptionalS("approval_policy", default=UNSET),
            }
        )
        return mapping

    @classmethod
    async def get_mapping_to_provider(
        cls, org_id: str, data: dict[str, Any], provider: GitHubProvider
    ) -> dict[str, Any]:
        mapping = await super().get_mapping_to_provider(org_id, data, provider)

        if "allow_github_owned_actions" in data:
            mapping.pop("allow_github_owned_actions")
            mapping["github_owned_allowed"] = S("allow_github_owned_actions")

        if "allow_verified_creator_actions" in data:
            mapping.pop("allow_verified_creator_actions")
            mapping["verified_allowed"] = S("allow_verified_creator_actions")

        if "allow_action_patterns" in data:
            mapping.pop("allow_action_patterns")
            mapping["patterns_allowed"] = S("allow_action_patterns")

        if "actions_can_approve_pull_request_reviews" in data:
            mapping.pop("actions_can_approve_pull_request_reviews")
            mapping["can_approve_pull_request_reviews"] = S("actions_can_approve_pull_request_reviews")

        if "fork_pr_approval_policy" in data:
            mapping.pop("fork_pr_approval_policy")
            mapping["approval_policy"] = S("fork_pr_approval_policy")

        return mapping

    def get_jsonnet_template_function(self, jsonnet_config: JsonnetConfig, extend: bool) -> str | None:
        return None

    def to_jsonnet(
        self,
        printer: IndentingPrinter,
        jsonnet_config: JsonnetConfig,
        context: PatchContext,
        extend: bool,
        default_object: EmbeddedModelObject,
    ) -> None:
        patch = self.get_patch_to(default_object)
        write_patch_object_as_json(patch, printer, False)
        printer.level_down()
        printer.println("},")
