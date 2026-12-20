#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""
Tests of the commands install-app and uninstall-app, run through the CLI with a real `otterdog.json`, so that the
credentials of the organization are resolved as in production.

GitHub is simulated: the REST API returns the app installations of the organization, and the web UI client, which
installs and uninstalls apps, reads the login of the bot account as the real one does. No answer of GitHub is
encoded here.
"""

import json
from typing import Any

import pretend
import pytest
from click.testing import CliRunner

from otterdog import cli

ORG_INT_ID = 4242

# the login of the bot account in the web UI, besides the API token
WEB_LOGIN = {"username": "test-bot", "password": "test-password", "twofa_seed": "JBSWY3DPEHPK3PXP"}


@pytest.fixture
def github(monkeypatch):
    """
    Simulates GitHub for both commands. `installations` are the app installations of the organization;
    `installation_reads` counts the reads of them over the REST API, `logins` and `web_actions` record what the web UI
    client did.
    """
    installations: list[dict] = []
    installation_reads: list[str] = []
    logins: list[tuple[str, str, str]] = []
    web_actions: list[tuple] = []

    class _WebClient:
        def __init__(self, credentials):
            self._credentials = credentials

        def _login(self) -> None:
            # reads the same values as WebClient._enter_username_and_password and _perform_2fa_verification, which
            # raise a RuntimeError when the credentials do not hold them
            logins.append((self._credentials.username, self._credentials.password, self._credentials.totp))

        async def install_github_app(self, org_int_id, app_slug):
            self._login()
            web_actions.append(("install", org_int_id, app_slug))

        async def uninstall_github_app(self, org_id, installation_id):
            self._login()
            web_actions.append(("uninstall", org_id, installation_id))

    async def get_app_installations(github_id):
        installation_reads.append(github_id)
        return installations

    async def get_id(github_id):
        return ORG_INT_ID

    class _Provider:
        def __init__(self, credentials):
            self.rest_api = pretend.stub(org=pretend.stub(get_app_installations=get_app_installations, get_id=get_id))
            self.web_client = _WebClient(credentials)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr("otterdog.operations.install_app.GitHubProvider", _Provider)
    monkeypatch.setattr("otterdog.operations.uninstall_app.GitHubProvider", _Provider)

    return pretend.stub(
        installations=installations, installation_reads=installation_reads, logins=logins, web_actions=web_actions
    )


@pytest.fixture
def otterdog(tmp_path, monkeypatch):
    """Runs a command of the CLI for the organization `test-org`, with the given credentials in `otterdog.json`."""
    # the CLI sets these globals, restore them after the test
    monkeypatch.setattr(cli, "_CONFIG", None)
    monkeypatch.setattr(cli, "_STATS", cli._StatsOptions(False, None, None))
    # do not reconfigure the logging of the test session, nor create a cache in the working directory
    monkeypatch.setattr(cli, "init_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, "set_github_cache", lambda cache: None)

    def run(*args: str, credentials: dict[str, Any]):
        config_file = tmp_path / "otterdog.json"
        organization = {"name": "test-org", "github_id": "test-org", "credentials": credentials}
        config_file.write_text(json.dumps({"defaults": {}, "organizations": [organization]}))
        return CliRunner().invoke(cli.cli, [*args, "-c", str(config_file), "test-org"])

    return run


def credentials(with_web_login: bool) -> dict[str, Any]:
    """Returns the credentials of the organization: the API token, and the web UI login of the bot if requested."""
    return {"provider": "plain", "api_token": "test-token", **(WEB_LOGIN if with_web_login else {})}


def test_install_app_logs_in_to_the_web_ui_as_the_bot_and_installs_the_app(github, otterdog):
    """
    Given an app that is not installed in the organization, and credentials that include the web UI login of the bot,
    when `install-app` runs,
    then it logs in to the web UI with that login, installs the app there, and exits with 0.
    """
    result = otterdog("install-app", "-a", "my-app", credentials=credentials(with_web_login=True))

    assert result.exit_code == 0, result.output
    assert "app installed." in result.output
    assert [(username, password) for username, password, _ in github.logins] == [("test-bot", "test-password")]
    assert github.web_actions == [("install", str(ORG_INT_ID), "my-app")]


@pytest.mark.parametrize("with_web_login", [True, False], ids=["with the web UI login", "with the API token only"])
def test_install_app_skips_an_installed_app(github, otterdog, with_web_login):
    """
    Given an app that is already installed in the organization, and credentials with or without the web UI login of
    the bot,
    when `install-app` runs,
    then it does not use the web UI, says the app is skipped, and exits with 0.
    """
    github.installations.append({"id": 17, "app_slug": "my-app"})

    result = otterdog("install-app", "-a", "my-app", credentials=credentials(with_web_login))

    assert result.exit_code == 0, result.output
    assert "app already installed, skipping." in result.output
    assert github.logins == []


def test_uninstall_app_logs_in_to_the_web_ui_as_the_bot_and_uninstalls_the_app(github, otterdog):
    """
    Given an app that is installed in the organization next to another one, and credentials that include the web UI
    login of the bot,
    when `uninstall-app` runs,
    then it logs in to the web UI with that login, uninstalls that installation of the app there, and exits with 0.
    """
    github.installations.extend([{"id": 16, "app_slug": "other-app"}, {"id": 17, "app_slug": "my-app"}])

    result = otterdog("uninstall-app", "-a", "my-app", credentials=credentials(with_web_login=True))

    assert result.exit_code == 0, result.output
    assert "uninstalled app." in result.output
    assert [(username, password) for username, password, _ in github.logins] == [("test-bot", "test-password")]
    assert github.web_actions == [("uninstall", "test-org", 17)]


@pytest.mark.parametrize("with_web_login", [True, False], ids=["with the web UI login", "with the API token only"])
def test_uninstall_app_does_not_use_the_web_ui_for_an_app_that_is_not_installed(github, otterdog, with_web_login):
    """
    Given an app that is not installed in the organization, and credentials with or without the web UI login of the
    bot,
    when `uninstall-app` runs,
    then it does not use the web UI and exits with 0.
    """
    github.installations.append({"id": 16, "app_slug": "other-app"})

    result = otterdog("uninstall-app", "-a", "my-app", credentials=credentials(with_web_login))

    assert result.exit_code == 0, result.output
    assert github.logins == []


@pytest.mark.parametrize(
    ("command", "installations"),
    [("install-app", []), ("uninstall-app", [{"id": 17, "app_slug": "my-app"}])],
    ids=["install-app", "uninstall-app"],
)
def test_app_command_without_the_web_ui_login_reports_invalid_credentials_when_it_needs_the_web_ui(
    github, otterdog, command, installations
):
    """
    Given credentials that hold only the API token, without the web UI login of the bot, and an app to install or to
    uninstall,
    when `install-app` or `uninstall-app` runs,
    then it reports invalid credentials and exits with 1, without using the web UI.
    """
    github.installations.extend(installations)

    result = otterdog(command, "-a", "my-app", credentials=credentials(with_web_login=False))

    assert result.exit_code == 1, result.output
    assert "invalid credentials" in result.output
    assert github.web_actions == []
