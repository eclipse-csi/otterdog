#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""Validation of the names and aliases of the repositories of an organization."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from otterdog.config import OtterdogConfig
from otterdog.credentials.inmemory_provider import InMemoryVault
from otterdog.jsonnet import JsonnetConfig
from otterdog.models import FailureType
from otterdog.models.github_organization import GitHubOrganization
from otterdog.providers.github import GitHubProvider


async def validation_failures(repositories: list[dict], failure_type: FailureType) -> list[str]:
    """Validates an organization with the given repositories and returns its failures of the given type."""
    organization = GitHubOrganization.from_model_data(
        {
            "project_name": "project",
            "github_id": "test-org",
            "settings": {"name": "test-org"},
            "repositories": [repo | {"private": False} for repo in repositories],
        }
    )
    jsonnet_config = MagicMock(spec=JsonnetConfig, template_dir="")
    jsonnet_config.default_org_config_for_org_id.return_value = {
        "project_name": "project",
        "github_id": "test-org",
        "settings": {"name": "test-org"},
    }
    context = await organization.validate(
        MagicMock(spec=OtterdogConfig, exclude_teams_pattern=None),
        jsonnet_config,
        InMemoryVault(),
        MagicMock(spec=GitHubProvider),
    )
    return [message for type_, message in context.validation_failures if type_ == failure_type]


@pytest.mark.parametrize("names", [["repo", "REPO"], ["repo", "repo"]], ids=["in another case", "the same"])
async def test_two_repositories_with_the_same_name_in_any_case_are_an_error(names):
    """
    Given two repositories whose names are the same, in any case,
    when the organization is validated,
    then an error names both repositories: GitHub resolves repository names case-insensitively, so it cannot hold
    both, and the name would designate either repository, e.g. in the selected repositories of an organization secret.
    """
    repositories = [{"name": name} for name in names]

    errors = await validation_failures(repositories, FailureType.ERROR)

    assert len(errors) == 1
    assert f'name="[bold]{names[1]}[/]"' in errors[0]
    assert f"as does repository '{names[0]}'" in errors[0]


@pytest.mark.parametrize(
    "repositories, other",
    [
        pytest.param(
            [{"name": "Tools"}, {"name": "toolbox", "aliases": ["tools"]}],
            "repository 'Tools'",
            id="the name of another repository",
        ),
        pytest.param(
            [{"name": "first", "aliases": ["old"]}, {"name": "toolbox", "aliases": ["OLD"]}],
            "the alias 'old' of repository 'first'",
            id="the alias of another repository",
        ),
    ],
)
async def test_an_alias_that_another_repository_uses_in_another_case_is_a_warning(repositories, other):
    """
    Given a repository whose alias is, in another case, a name or alias of another repository, e.g. a former name kept
    as a record after the name was given to another repository,
    when the organization is validated,
    then a warning for the alias names the other repository, and no error is reported: the configuration was valid
    before, and the alias is only needed until the rename is applied.
    """
    warnings = await validation_failures(repositories, FailureType.WARNING)
    errors = await validation_failures(repositories, FailureType.ERROR)

    (warning,) = [message for message in warnings if 'name="[bold]toolbox[/]"' in message]
    assert f"which designates the same repository as {other}" in warning
    assert errors == []


@pytest.mark.parametrize(
    "repositories, other",
    [
        pytest.param(
            [{"name": "tools"}, {"name": "toolbox", "aliases": ["tools"]}],
            "repository 'tools'",
            id="the name of another repository",
        ),
        pytest.param(
            [{"name": "first", "aliases": ["old"]}, {"name": "toolbox", "aliases": ["old"]}],
            "the alias 'old' of repository 'first'",
            id="the alias of another repository",
        ),
        pytest.param(
            [{"name": "Tools", "aliases": ["tools"]}, {"name": "toolbox", "aliases": ["tools"]}],
            "the alias 'tools' of repository 'Tools'",
            id="the former name of a repository renamed to another case",
        ),
        pytest.param(
            [{"name": "Tools"}, {"name": "first", "aliases": ["tools"]}, {"name": "toolbox", "aliases": ["tools"]}],
            "the alias 'tools' of repository 'first'",
            id="the alias of another repository, next to a name in another case",
        ),
    ],
)
async def test_an_alias_that_is_exactly_a_name_of_another_repository_is_an_error(repositories, other):
    """
    Given a repository whose alias is exactly, in the same case, a name or alias of another repository,
    when the organization is validated,
    then an error names the alias and the other repository: `plan` cannot match such names to the live repositories
    and fails with `duplicate item found with key`.
    """
    errors = await validation_failures(repositories, FailureType.ERROR)

    (error,) = [message for message in errors if 'name="[bold]toolbox[/]"' in message]
    assert f"has the alias '{repositories[-1]['aliases'][0]}', which is also {other}" in error


async def test_a_repository_renamed_to_another_case_of_its_name_is_valid():
    """
    Given a repository whose alias is its former name, which differs from its name only in case,
    when the organization is validated,
    then neither an error nor a warning is reported for its names.
    """
    repositories = [{"name": "Repo", "aliases": ["repo"]}, {"name": "other"}]

    errors = await validation_failures(repositories, FailureType.ERROR)
    warnings = await validation_failures(repositories, FailureType.WARNING)

    assert errors == []
    assert [message for message in warnings if "has the alias" in message] == []
