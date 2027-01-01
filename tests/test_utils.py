#  *******************************************************************************
#  Copyright (c) 2023-2024 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import asyncio
import os
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from rich.markup import render

from otterdog.utils import (
    UNSET,
    IndentingPrinter,
    _make_jsonnet_import_callback,
    camel_to_snake_case,
    deep_merge_dict,
    escape_value,
    format_date_for_csv,
    is_different_ignoring_order,
    is_ghsa_repo,
    jsonnet_evaluate_file,
    jsonnet_evaluate_snippet,
    parse_template_url,
    patch_to_other,
    restrict_jsonnet_imports,
    run_command_sync,
    snake_to_camel_case,
    snake_to_normal_case,
    task_group,
    write_patch_object_as_json,
)


def test_is_different_ignoring_order():
    assert is_different_ignoring_order(1, 2) is True
    assert is_different_ignoring_order(None, None) is False
    assert is_different_ignoring_order(1, None) is True
    assert is_different_ignoring_order(None, 1) is True

    assert is_different_ignoring_order([], []) is False
    assert is_different_ignoring_order([1], [1]) is False
    assert is_different_ignoring_order([1, 2], [2, 1]) is False
    assert is_different_ignoring_order(["Hello"], ["World"]) is True
    assert is_different_ignoring_order(["Hello", "World"], ["World", "Hello"]) is False

    assert is_different_ignoring_order({"a": 1}, {"a": 1}) is False
    assert is_different_ignoring_order({"a": 1}, {"b": 1}) is True
    assert is_different_ignoring_order({}, {"a": 1}) is True
    assert is_different_ignoring_order({"a": 1, "b": 2}, {"b": 2, "a": 1}) is False

    assert is_different_ignoring_order({"a"}, {"a"}) is False
    assert is_different_ignoring_order({"a", "b"}, {"b", "a"}) is False

    assert is_different_ignoring_order(UNSET, UNSET) is False
    assert is_different_ignoring_order(1, UNSET) is True


def test_patch_to_other():
    assert patch_to_other(1, 1) == (False, None)
    assert patch_to_other(1, 2) == (True, 1)

    assert patch_to_other([1], [1]) == (False, None)
    assert patch_to_other([1, 2], [1]) == (True, [2])
    assert patch_to_other([1, 2], [2, 1]) == (False, None)


def test_write_patch_object_as_json_replace_keys():
    output = StringIO()

    write_patch_object_as_json(
        {"appended": ["a"], "replaced": ["b"]}, IndentingPrinter(output), replace_keys={"replaced"}
    )

    jsonnet = output.getvalue()
    assert "appended+: [" in jsonnet
    assert "replaced: [" in jsonnet
    assert "replaced+:" not in jsonnet


@pytest.mark.parametrize("value", ["a", "a[/b]", "a\\", "a\\\\", "[b]\\", "\\[b]", "\\", ""])
def test_escape_value(value):
    assert render(f"'{escape_value(value)}' [bold]b[/]").plain == f"'{value}' b"


def test_snake_to_camel_case():
    assert snake_to_camel_case("name") == "name"
    assert snake_to_camel_case("required_status_checks") == "requiredStatusChecks"
    assert snake_to_camel_case("required__status_checks") == "requiredStatusChecks"


def test_snake_to_normal_case():
    assert snake_to_normal_case("name") == "Name"
    assert snake_to_normal_case("required_status_checks") == "Required Status Checks"
    assert snake_to_normal_case("required__status_checks") == "Required Status Checks"


def test_camel_to_snake_case():
    assert camel_to_snake_case("name") == "name"
    assert camel_to_snake_case("requiredStatusChecks") == "required_status_checks"
    assert camel_to_snake_case("RequiredStatusChecks") == "required_status_checks"
    assert camel_to_snake_case("someXYZ") == "some_xyz"


def test_parse_template_url():
    assert parse_template_url("https://github.com/EclipseFdn/otterdog-defaults#otterdog-defaults.libsonnet@main") == (
        "https://github.com/EclipseFdn/otterdog-defaults",
        "otterdog-defaults.libsonnet",
        "main",
    )

    with pytest.raises(ValueError):
        assert parse_template_url("https://github.com/EclipseFdn/otterdog-defaults#otterdog-defaults.libsonnet")

    with pytest.raises(ValueError):
        parse_template_url("https://github.com/EclipseFdn/otterdog-defaults")


def test_is_ghsa_repo():
    assert is_ghsa_repo("name") is False
    assert is_ghsa_repo("name-wqjm-x66q-r2c6") is False
    assert is_ghsa_repo("jiro-ghsa-wqjm-x66q-r2c6") is True


def test_deep_merge_dict():
    src = {
        "first": {"Matt": 10, "Arnie": 2},
        "second": {"Peter": 2},
    }
    dst = {
        "first": {"Matt": 1},
        "third": {"Maria": 3},
    }

    assert deep_merge_dict(src, dst) == {
        "first": {"Matt": 10, "Arnie": 2},
        "second": {"Peter": 2},
        "third": {"Maria": 3},
    }


def test_format_date_for_csv():
    # Expected inputs are None or valid ISO 8601 Zulu timestamps
    assert format_date_for_csv(None) == ""

    assert format_date_for_csv("2024-03-15T14:30:45Z") == "2024-03-15 14:30:45"
    assert format_date_for_csv("2023-01-01T00:00:00Z") == "2023-01-01 00:00:00"
    assert format_date_for_csv("2023-12-31T23:59:59Z") == "2023-12-31 23:59:59"


def test_jsonnet_import_callback_returns_files_inside_root(tmp_path: Path):
    (tmp_path / "vendor").mkdir()
    inside = tmp_path / "vendor" / "lib.libsonnet"
    inside.write_bytes(b"{ x: 1 }")

    callback = _make_jsonnet_import_callback(str(tmp_path))

    # absolute path inside the root is returned
    resolved, content = callback("", str(inside))
    assert resolved == os.path.realpath(str(inside))
    assert content == "{ x: 1 }"

    # relative path resolved against a base inside the root is returned
    resolved2, content2 = callback(str(tmp_path / "vendor"), "lib.libsonnet")
    assert resolved2 == os.path.realpath(str(inside))
    assert content2 == "{ x: 1 }"


def test_jsonnet_import_callback_rejects_absolute_outside_root(tmp_path: Path):
    callback = _make_jsonnet_import_callback(str(tmp_path))

    with pytest.raises(RuntimeError, match="not allowed"):
        callback("", "/etc/hosts")


def test_jsonnet_import_callback_rejects_parent_traversal(tmp_path: Path):
    sub = tmp_path / "sub"
    sub.mkdir()
    callback = _make_jsonnet_import_callback(str(sub))

    # ../ from a base inside the root must not resolve outside the root
    with pytest.raises(RuntimeError, match="not allowed"):
        callback(str(sub), "../../../etc/hosts")


def test_jsonnet_import_callback_resolves_symlinks(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("payload")

    link = root / "linked.libsonnet"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):  # pragma: no cover - platforms without symlinks
        pytest.skip("symlinks not supported on this platform")

    callback = _make_jsonnet_import_callback(str(root))
    # symlinks are resolved before the containment check, so a link pointing
    # outside the root is rejected
    with pytest.raises(RuntimeError, match="not allowed"):
        callback("", str(link))


def test_jsonnet_import_callback_rejects_traversal_out_of_the_packaged_defaults(tmp_path: Path):
    callback = _make_jsonnet_import_callback(str(tmp_path))
    with pytest.raises(RuntimeError, match="not allowed"):
        callback(str(tmp_path), "otterdog/resources/defaults/../../utils.py")


@pytest.mark.parametrize("restricted", [False, True], ids=["cli", "webapp"])
def test_evaluate_file_imports_packaged_defaults(tmp_path: Path, restricted: bool):
    config = tmp_path / "example.jsonnet"
    config.write_text(
        "local orgs = import 'otterdog/resources/defaults/otterdog-defaults.libsonnet';\n"
        "{ repo: orgs.newRepo('example').name }\n"
    )

    assert jsonnet_evaluate_file(str(config), import_base_dir=str(tmp_path) if restricted else None) == {
        "repo": "example"
    }


def test_evaluate_with_restrict_import(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("payload")

    with restrict_jsonnet_imports(str(root)):
        snippet = f'{{ outside: importstr "{outside}" }}'
        with pytest.raises(RuntimeError, match="not allowed"):
            jsonnet_evaluate_snippet(snippet)


def test_evaluate_with_restrict_import_allowed(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    inside = tmp_path / "root" / "inside.txt"
    inside.write_text("payload")

    with restrict_jsonnet_imports(str(root)):
        snippet = f'{{ inside: importstr "{inside}" }}'
        result = jsonnet_evaluate_snippet(snippet)
        assert result["inside"] == "payload"


def test_evaluate_without_restricting_import(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("payload")

    snippet = f'{{ outside: importstr "{outside}" }}'
    result = jsonnet_evaluate_snippet(snippet)
    assert result["outside"] == "payload"


_long_string = "Too long to fit console width"


@pytest.mark.parametrize(
    "method,long_string,soft_wrap,expected_newlines",
    [
        ("print", _long_string, False, 1),
        ("print", _long_string, True, 0),
        ("print", _long_string + "\n", False, 2),
        ("print", _long_string + "\n", True, 1),
        ("println", _long_string, False, 2),
        ("println", _long_string, True, 1),
        ("print", _long_string, None, 1),
        ("println", _long_string, None, 2),
    ],
)
def test_print_with_soft_wrap(method, long_string, soft_wrap, expected_newlines):
    # Create printer with console width that is narrower than the input string
    captured_output = StringIO()
    printer = IndentingPrinter(captured_output)
    printer._console.width = 20

    # Call `print` or `println` with default or passed soft_wrap
    print_method = getattr(printer, method)
    if soft_wrap is None:
        print_method(long_string)
    else:
        print_method(long_string, soft_wrap=soft_wrap)

    # Assert newline count in captured output
    assert captured_output.getvalue().count("\n") == expected_newlines


def test_run_command_sync_returns_streams_separately():
    status, stdout, stderr = run_command_sync(
        sys.executable,
        "-c",
        "import sys; sys.stdout.write('out'); sys.stderr.write('err'); sys.exit(3)",
    )

    assert status == 3
    assert stdout == "out"
    assert stderr == "err"


def test_run_command_sync_strips_exactly_one_trailing_newline():
    # the previous shell based implementation stripped a single trailing newline, the helper must too,
    # otherwise every retrieved secret would silently change value
    _, stdout, _ = run_command_sync(sys.executable, "-c", r"import sys; sys.stdout.write('secret\n\n')")
    assert stdout == "secret\n"

    _, stdout, _ = run_command_sync(sys.executable, "-c", r"import sys; sys.stdout.write('  padded  ')")
    assert stdout == "  padded  "


def test_run_command_sync_does_not_interpret_shell_metacharacters():
    value = "$(echo substituted); echo chained && echo `backticked`"

    _, stdout, _ = run_command_sync(
        sys.executable,
        "-c",
        "import sys; sys.stdout.write(sys.argv[1])",
        value,
    )

    # the value is handed to the process verbatim as a single argument
    assert stdout == value


def test_run_command_sync_never_uses_a_shell(monkeypatch):
    captured = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    run_command_sync("bw", "get", "item", "a; echo chained")

    assert captured["args"] == ["bw", "get", "item", "a; echo chained"]
    assert not captured["kwargs"].get("shell", False)


def test_run_command_sync_reports_a_missing_executable(monkeypatch, tmp_path: Path):
    # like a shell, report exit status 127 instead of raising, so that callers can turn it
    # into a meaningful error (e.g. an inaccessible vault)
    monkeypatch.setenv("PATH", str(tmp_path))

    status, stdout, stderr = run_command_sync("pass", "ls")

    assert status == 127
    assert stdout == ""
    assert "failed to execute 'pass'" in stderr


def test_run_command_sync_inherits_the_environment(monkeypatch, tmp_path: Path):
    # pass/bw/gpg are environment driven (PASSWORD_STORE_DIR, BW_SESSION, GPG_TTY);
    # dropping the shell must not change what the child process sees
    store = str(tmp_path / "store")
    monkeypatch.setenv("PASSWORD_STORE_DIR", store)

    _, stdout, _ = run_command_sync(
        sys.executable,
        "-c",
        "import os, sys; sys.stdout.write(os.environ.get('PASSWORD_STORE_DIR', ''))",
    )

    assert stdout == store


async def test_task_group_returns_the_results_of_its_tasks():
    async def double(value: int) -> int:
        await asyncio.sleep(0)
        return 2 * value

    async with task_group() as group:
        tasks = [group.create_task(double(value)) for value in range(3)]

    assert [task.result() for task in tasks] == [0, 2, 4]


async def test_task_group_raises_the_failure_of_a_task_as_is_and_cancels_the_others():
    pending: list[asyncio.Task] = []

    async def fail() -> None:
        raise ValueError("failed")

    async def run_failing_task() -> None:
        async with task_group() as group:
            pending.append(group.create_task(asyncio.Event().wait()))
            group.create_task(fail())

    with pytest.raises(ValueError, match="failed"):
        await run_failing_task()

    assert pending[0].cancelled()


async def test_task_group_raises_the_failure_of_its_body_as_is():
    pending: list[asyncio.Task] = []

    async def run_failing_body() -> None:
        async with task_group() as group:
            pending.append(group.create_task(asyncio.Event().wait()))
            raise KeyError("body")

    with pytest.raises(KeyError):
        await run_failing_body()

    assert pending[0].cancelled()
