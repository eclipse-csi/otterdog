#  *******************************************************************************
#  Copyright (c) 2024 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from otterdog.config import OtterdogConfig, load_json_or_jsonnet
from otterdog.models.github_organization import GitHubOrganization
from otterdog.utils import restrict_jsonnet_imports

# Type alias for the temporary file creation function
CreateTmpFile = Callable[[str, str], Path]


@pytest.fixture
def create_tmp_file():
    """Factory fixture to create temporary files."""
    with TemporaryDirectory() as temp_dir:

        def _create(filename: str, content: str) -> Path:
            test_file = Path(temp_dir) / filename
            _ = test_file.write_text(content)
            return test_file

        yield _create


def test_config_loading():
    """Test that loading from JSON and Jsonnet yields the same configuration."""

    def _get_config_file(filename: str) -> str:
        return str(Path(__file__).parent / filename)

    config_json = OtterdogConfig.from_file(_get_config_file("models/resources/otterdog.json"), False)
    config_jsonnet = OtterdogConfig.from_file(_get_config_file("models/resources/otterdog.jsonnet"), False)

    # Compare the actual configuration data, not object identity
    assert config_json.configuration == config_jsonnet.configuration
    assert config_json.local_mode == config_jsonnet.local_mode
    assert config_json.project_names == config_jsonnet.project_names
    assert config_json.organization_names == config_jsonnet.organization_names


def test_load_json(create_tmp_file: CreateTmpFile):
    """Test loading a valid JSON file."""
    test_file = create_tmp_file("test.json", '{"key": "value", "nested": {"data": 123}}')

    data = load_json_or_jsonnet(test_file)

    assert data == {"key": "value", "nested": {"data": 123}}


def test_load_jsonnet(create_tmp_file: CreateTmpFile):
    """Test loading a valid Jsonnet file."""
    test_file = create_tmp_file("test.jsonnet", 'local V=123; { key: "value", nested: { data: V } }')

    data = load_json_or_jsonnet(test_file)

    assert data == {"key": "value", "nested": {"data": 123}}


def test_load_json_invalid(create_tmp_file: CreateTmpFile):
    """Ensure invalid JSON syntax raises a human readable error."""

    test_file = create_tmp_file("invalid.json", '{"invalid": "json" "missing": "comma"}')

    with pytest.raises(RuntimeError) as exc_info:
        _ = load_json_or_jsonnet(test_file)

    error_message = str(exc_info.value)
    assert "failed to parse json file" in error_message
    assert "invalid.json" in error_message


def test_load_jsonnet_invalid(create_tmp_file: CreateTmpFile):
    """Ensure invalid Jsonnet raises a human readable error."""

    test_file = create_tmp_file("invalid.jsonnet", "{ key: undefined_variable }")

    with pytest.raises(RuntimeError) as exc_info:
        _ = load_json_or_jsonnet(test_file)

    error_message = str(exc_info.value)
    assert "failed to evaluate jsonnet file" in error_message
    assert "invalid.jsonnet" in error_message


def test_load_json_not_object(create_tmp_file: CreateTmpFile):
    """Ensure that JSON containing a non-object (array) raises a human readable error."""

    test_file = create_tmp_file("array.json", '["this", "is", "an", "array"]')

    with pytest.raises(TypeError) as exc_info:
        _ = load_json_or_jsonnet(test_file)

    error_message = str(exc_info.value)
    assert "expected JSON object" in error_message
    assert "array.json" in error_message


def test_load_jsonnet_not_object(create_tmp_file: CreateTmpFile):
    """Ensure that Jsonnet evaluating to a non-object (array) raises a human readable error."""

    test_file = create_tmp_file("array.jsonnet", '["this", "is", "an", "array"]')

    with pytest.raises(TypeError) as exc_info:
        _ = load_json_or_jsonnet(test_file)

    error_message = str(exc_info.value)
    assert "expected JSON object" in error_message
    assert "array.jsonnet" in error_message


_MINIMAL_OTTERDOG_JSON = """\
{
  "defaults": {
    "jsonnet": {
      "base_template": "https://github.com/test/test#test.libsonnet@main",
      "config_dir": "."
    }
  },
  "organizations": []
}
"""


def test_from_file_loads_defaults_override_when_present(create_tmp_file: CreateTmpFile):
    """from_file() must merge .otterdog-defaults.json into configuration["defaults"]."""
    config_file = create_tmp_file("otterdog.json", _MINIMAL_OTTERDOG_JSON)
    create_tmp_file(
        ".otterdog-defaults.json",
        '{"pass": {"password_store_dir": "/custom/store"}}',
    )

    config = OtterdogConfig.from_file(str(config_file), False)

    assert config.configuration["defaults"]["pass"]["password_store_dir"] == "/custom/store"


def test_from_file_skips_defaults_override_when_absent(create_tmp_file: CreateTmpFile):
    """from_file() must not fail and must leave defaults untouched when .otterdog-defaults.json is absent."""
    config_file = create_tmp_file("otterdog.json", _MINIMAL_OTTERDOG_JSON)

    config = OtterdogConfig.from_file(str(config_file), False)

    assert "pass" not in config.configuration.get("defaults", {})


def test_from_file_loads_defaults_override_even_with_explicit_working_dir(create_tmp_file: CreateTmpFile):
    """from_file() must load .otterdog-defaults.json from config_file_dir regardless of working_dir.

    Regression test: previously the load was gated on `working_dir is None`, which caused
    .otterdog-defaults.json to never be loaded when OTTERDOG_CONFIG_ROOT was set (because
    working_dir was always populated from os.curdir in cli.py).
    """
    config_file = create_tmp_file("otterdog.json", _MINIMAL_OTTERDOG_JSON)
    create_tmp_file(
        ".otterdog-defaults.json",
        '{"pass": {"password_store_dir": "/custom/store"}}',
    )
    different_working_dir = str(config_file.parent)

    config = OtterdogConfig.from_file(str(config_file), False, working_dir=different_working_dir)

    assert config.configuration["defaults"]["pass"]["password_store_dir"] == "/custom/store"


def _config_with_defaults(defaults: dict) -> OtterdogConfig:
    with TemporaryDirectory() as temp_dir:
        return OtterdogConfig.from_dict({"defaults": defaults, "organizations": []}, False, temp_dir)


def test_cost_policy_defaults_to_github_free_cache_size():
    assert _config_with_defaults({}).cost_policy.free_max_cache_size_gb == 10


def test_cost_policy_reads_configured_free_cache_size():
    config = _config_with_defaults({"cost_policy": {"free_max_cache_size_gb": 25}})

    assert config.cost_policy.free_max_cache_size_gb == 25


@pytest.mark.parametrize("value", [-1, "10", 1.5, True, None])
def test_cost_policy_rejects_invalid_free_cache_size(value):
    config = _config_with_defaults({"cost_policy": {"free_max_cache_size_gb": value}})

    with pytest.raises(RuntimeError, match="free_max_cache_size_gb"):
        _ = config.cost_policy


@pytest.mark.parametrize("local_mode", [False, True])
async def test_an_organization_without_base_template_uses_the_packaged_defaults(tmp_path, local_mode):
    config = OtterdogConfig.from_dict(
        {"organizations": [{"name": "my-org", "github_id": "my-org"}]}, local_mode, str(tmp_path)
    )
    jsonnet_config = config.get_organization_config("my-org").jsonnet_config
    config_file = Path(jsonnet_config.org_config_file)
    config_file.parent.mkdir(parents=True)
    config_file.write_text(f"local orgs = {jsonnet_config.import_statement};\norgs.newOrg('my-org', 'my-org')\n")
    files = set(tmp_path.rglob("*"))

    await jsonnet_config.init_template()
    organization = GitHubOrganization.load_from_file("my-org", str(config_file))
    # the webapp confines the imports to the directory of the organization
    with restrict_jsonnet_imports(jsonnet_config.org_dir):
        assert GitHubOrganization.load_from_file("my-org", str(config_file)) == organization
        defaults = jsonnet_config.default_org_config_for_org_id("my-org", "my-org")

    assert jsonnet_config.import_statement == "import 'otterdog/resources/defaults/otterdog-defaults.libsonnet'"
    assert organization.settings.default_repository_permission == defaults["settings"]["default_repository_permission"]
    # the packaged defaults are read in place, nothing is vendored
    assert set(tmp_path.rglob("*")) == files


@pytest.mark.parametrize("local_mode", [False, True])
async def test_a_stale_vendored_template_is_not_used_without_base_template(tmp_path, local_mode):
    """An organization that dropped `base_template` but still imports its vendored copy fails, like in the webapp."""
    # given an organization vendored from a former base template, whose configuration still imports it
    config = OtterdogConfig.from_dict(
        {"organizations": [{"name": "my-org", "github_id": "my-org"}]}, local_mode, str(tmp_path)
    )
    jsonnet_config = config.get_organization_config("my-org").jsonnet_config
    vendored = Path(jsonnet_config.org_dir) / "vendor" / "otterdog" / "otterdog-defaults.libsonnet"
    vendored.parent.mkdir(parents=True)
    vendored.write_text("{ newOrg(name, id):: { project_name: name, github_id: id } }")
    config_file = Path(jsonnet_config.org_config_file)
    config_file.write_text(
        "local orgs = import 'vendor/otterdog/otterdog-defaults.libsonnet';\norgs.newOrg('my-org', 'my-org')\n"
    )

    # when the template is initialized without base template
    await jsonnet_config.init_template()

    # then the stale copy is removed, so the configuration no longer evaluates
    assert not (Path(jsonnet_config.org_dir) / "vendor").exists()
    with pytest.raises(RuntimeError):
        GitHubOrganization.load_from_file("my-org", str(config_file))


def _config_with_templates(working_dir: Path, base_template: str, org_template: str | None = None) -> OtterdogConfig:
    organization = {"name": "my-org", "github_id": "my-org", "credentials": {"provider": "plain"}}
    if org_template is not None:
        organization["base_template"] = org_template

    return OtterdogConfig.from_dict(
        {"defaults": {"jsonnet": {"base_template": base_template}}, "organizations": [organization]},
        False,
        str(working_dir),
    )


def test_a_relative_local_base_template_is_relative_to_the_otterdog_configuration(tmp_path):
    config = _config_with_templates(tmp_path, "defaults/my-defaults.libsonnet")
    jsonnet_config = config.get_organization_config("my-org").jsonnet_config

    assert jsonnet_config.base_template_repo_name == "defaults"
    assert jsonnet_config.base_template_file_name == "my-defaults.libsonnet"
    assert jsonnet_config._base_template_local_dir == str(tmp_path / "defaults")


def test_an_absolute_local_base_template_is_kept(tmp_path):
    config = _config_with_templates(tmp_path, "/etc/otterdog/shared/my-defaults.libsonnet")
    jsonnet_config = config.get_organization_config("my-org").jsonnet_config

    assert jsonnet_config._base_template_local_dir == "/etc/otterdog/shared"


def test_the_base_template_of_an_organization_overrides_the_default(tmp_path):
    config = _config_with_templates(
        tmp_path,
        "https://github.com/example/otterdog-defaults#otterdog-defaults.libsonnet@main",
        org_template="local/my-defaults.libsonnet",
    )
    jsonnet_config = config.get_organization_config("my-org").jsonnet_config

    assert jsonnet_config._base_template_local_dir == str(tmp_path / "local")


def test_a_github_base_template_is_not_changed(tmp_path):
    config = _config_with_templates(
        tmp_path, "https://github.com/example/otterdog-defaults#otterdog-defaults.libsonnet@main"
    )
    jsonnet_config = config.get_organization_config("my-org").jsonnet_config

    assert jsonnet_config._base_template_local_dir is None
    assert jsonnet_config.base_template_repo_name == "otterdog-defaults"
