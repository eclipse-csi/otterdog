#  *******************************************************************************
#  Copyright (c) 2023-2025 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from collections.abc import Mapping
from importlib.resources import files
from typing import Any

from pretend import stub
from rich.console import Console

from otterdog.jsonnet import JsonnetConfig
from otterdog.models import FailureType, ModelObject, ValidationContext
from otterdog.models.organization_ruleset import OrganizationRuleset
from otterdog.utils import jsonnet_evaluate_snippet

from . import ModelTest

DEFAULTS = files("otterdog").joinpath("resources", "defaults", "otterdog-defaults.libsonnet")


class OrganizationRulesetTest(ModelTest):
    def create_model(self, data: Mapping[str, Any]) -> ModelObject:
        return OrganizationRuleset.from_model_data(data)

    @property
    def template_function(self) -> str:
        return JsonnetConfig.create_org_ruleset

    @property
    def model_data(self):
        raise NotImplementedError

    @property
    def provider_data(self):
        raise NotImplementedError


def org_ruleset_data(extension: str = "") -> dict[str, Any]:
    return jsonnet_evaluate_snippet(f"local orgs = import '{DEFAULTS}'; orgs.newOrgRuleset('main') {{ {extension} }}")


def warnings(ruleset: OrganizationRuleset, repo_names: tuple[str, ...] = ("my-repo", "other-repo")) -> list[str]:
    context = ValidationContext(
        root_object=stub(settings=stub(plan="enterprise"), repositories=[stub(name=x) for x in repo_names]),
        secret_resolver=stub(),
        template_dir="",
        org_members=set(),
        default_team_names=set(),
        exclude_teams_pattern=None,
    )
    ruleset.validate(context, stub(get_model_header=lambda _=None: 'org[name="my-org"]'))
    return [message for failure_type, message in context.validation_failures if failure_type == FailureType.WARNING]


def test_every_repo_name_pattern_is_matched_against_all_repositories():
    data = org_ruleset_data("include_repo_names: ['my-repo', 'other-*'], exclude_repo_names: ['other-repo']")

    assert warnings(OrganizationRuleset.from_model_data(data)) == []


def test_repo_name_pattern_matching_no_repository_is_a_warning():
    ruleset = OrganizationRuleset.from_model_data(org_ruleset_data("include_repo_names: ['my-repo', 'test-rep[/o]']"))

    (message,) = warnings(ruleset)

    # the pattern is shown as written, not parsed as markup
    console = Console(width=200)
    with console.capture() as capture:
        console.print(message)
    assert "has an 'include_repo_names' pattern 'test-rep[/o]' that does not match any existing repository" in (
        capture.get()
    )


def test_protect_repo_names_with_include_repo_names_missing_from_the_configuration():
    for missing in (["include_repo_names"], ["include_repo_names", "exclude_repo_names"]):
        data = org_ruleset_data("protect_repo_names: true")
        for key in missing:
            data.pop(key)

        assert warnings(OrganizationRuleset.from_model_data(data)) == []


def test_protect_repo_names_with_empty_include_repo_names_is_a_warning():
    with_exclude_repo_names = org_ruleset_data("protect_repo_names: true, exclude_repo_names: ['my-repo']")
    without_exclude_repo_names = org_ruleset_data("protect_repo_names: true")
    without_exclude_repo_names.pop("exclude_repo_names")

    for data in (with_exclude_repo_names, without_exclude_repo_names):
        ruleset = OrganizationRuleset.from_model_data(data)

        assert warnings(ruleset) == [
            f"{ruleset.get_model_header()} has 'protect_repo_names' set to 'True' but 'include_repo_names' is empty."
        ]


def test_protect_repo_names_without_repo_names_is_a_warning():
    ruleset = OrganizationRuleset.from_model_data(org_ruleset_data("protect_repo_names: true"))

    assert warnings(ruleset) == [
        f"{ruleset.get_model_header()} has 'protect_repo_names' set to 'True' but 'include_repo_names' is empty."
    ]
