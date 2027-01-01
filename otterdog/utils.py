#  *******************************************************************************
#  Copyright (c) 2023-2025 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, Self, TextIO, TypeGuard, TypeVar
from urllib.parse import urlparse

from rich.console import Console
from rich.markup import escape

from otterdog.logging import _print_message, get_logger, is_info_enabled

if TYPE_CHECKING:
    from argparse import Namespace
    from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence

T = TypeVar("T")

_logger = get_logger(__name__)


class _Unset:
    """
    A marker class to indicate that a value is unset and thus should
    not be considered. This is different to None.
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "<UNSET>"

    def __bool__(self) -> Literal[False]:
        return False

    def __copy__(self):
        return UNSET

    def __deepcopy__(self, memo: dict[int, Any]):
        return UNSET


UNSET = _Unset()


def is_unset(value: Any) -> bool:
    """
    Returns whether the given value is an instance of Unset.
    """
    return value is UNSET


def is_set_and_valid(value: Any) -> bool:
    return not is_unset(value) and value is not None


def is_set_and_present(value: T | None) -> TypeGuard[T]:
    return is_set_and_valid(value)


def unwrap(value: T | None, error_message: str = "unexpected None when unwrapping value") -> T:
    """
    Will unwrap the given value or raise a ValueError if it is None

    :param value: the optional value to unwrap
    :param error_message: the error message when failing to unwrap
    :return: the value or a ValueError if it is None
    """
    if value is None:
        raise ValueError(error_message)
    else:
        return value


def expect_type(value: Any, expected_type: type[T]) -> T:
    if isinstance(value, expected_type):
        return value
    else:
        raise TypeError(f"unexpected value of type '{type(value)}' while '{expected_type}' was expected")


class ExclusionPatterns:
    """
    A list of regular expressions of which each is compiled and matched independently,
    so that numbered groups and backreferences keep their meaning within a single pattern.
    """

    def __init__(self, patterns: list[str]) -> None:
        self._patterns = [re.compile(pattern) for pattern in patterns]

    @property
    def pattern(self) -> str:
        return "|".join(pattern.pattern for pattern in self._patterns)

    def match(self, value: str) -> bool:
        return any(pattern.match(value) for pattern in self._patterns)


@dataclass
class Change(Generic[T]):
    from_value: T | None
    to_value: T | None


def is_different_ignoring_order(value: Any, other_value: Any) -> bool:
    """
    Checks whether two values are considered to be equal.
    Note: two lists are considered to be equal if they contain the same elements,
    regardless or the order.
    """
    if isinstance(value, list) and isinstance(other_value, list):
        return sorted(value) != sorted(other_value)
    elif isinstance(value, dict) and isinstance(other_value, dict):
        # Compare keys first so removals are detected even when only one side has entries.
        if value.keys() != other_value.keys():
            return True

        for key, item_value in value.items():
            other_item_value = other_value.get(key, None)
            if isinstance(item_value, list) and isinstance(other_item_value, list):
                if sorted(item_value) != sorted(other_item_value):
                    return True
            else:
                if item_value != other_item_value:
                    return True

        return False

    return value != other_value


def patch_to_other(value: Any, other_value: Any) -> tuple[bool, Any]:
    if isinstance(value, dict):
        if len(other_value) == 0:
            if len(value) > 0:
                return True, value
            else:
                return False, None
        else:
            diff = dict(value)

            for k, v in other_value.items():
                if diff.get(k) == v:
                    diff.pop(k)

            if len(diff) == 0:
                return False, None
            else:
                return True, diff
    elif isinstance(value, list):
        sorted_value_list = sorted(value)

        if other_value is None:
            return True, sorted_value_list

        sorted_other_list = sorted(other_value)

        if sorted_value_list != sorted_other_list:
            diff = _diff_list(sorted_value_list, sorted_other_list)  # type: ignore
            if len(diff) > 0:
                return True, diff
            else:
                return False, diff
    else:
        if value != other_value:
            return True, value

    # values are not different, no patch generated
    return False, None


def _diff_list(list1: list[T], list2: list[T]) -> list[T]:
    s = set(list2)
    return [x for x in list1 if x not in s]


def write_patch_object_as_json(
    diff_object: dict[str, Any],
    printer: IndentingPrinter,
    close_object: bool = True,
    replace_keys: Collection[str] = (),
) -> None:
    # Lists are appended to their default value, except the ones in replace_keys
    # which are written as a whole and replace their default value.

    # Local helper function to safely quote keys for jsonnet output.
    # jsonnet allows unquoted keys only if they match ^[A-Za-z_][A-Za-z0-9_]*$.
    def quote_key(key: str) -> str:
        return key if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key) else json.dumps(key)

    if close_object is True and len(diff_object) == 0:
        printer.println(",")
        return

    printer.println(" {")
    printer.level_up()

    for key, value in sorted(diff_object.items()):
        if is_unset(value):
            _logger.warning("key '%s' defined in default configuration not present in config, skipping", key)
            continue

        if isinstance(value, list):
            printer.println(f"{key}{'' if key in replace_keys else '+'}: [")
            printer.level_up()
            num_items = len(value)
            for index, item in enumerate(value):
                if index < num_items - 1:
                    printer.println(f"{json.dumps(item, ensure_ascii=False)},")
                else:
                    printer.println(f"{json.dumps(item, ensure_ascii=False)}")
            printer.level_down()
            printer.println("],")
        elif isinstance(value, dict):
            printer.println(f"{key}+: {{")
            printer.level_up()
            num_items = len(value)
            for index, (k, v) in enumerate(value.items()):
                qk = quote_key(k)
                if index < num_items - 1:
                    printer.println(f"{qk}: {json.dumps(v, ensure_ascii=False)},")
                else:
                    printer.println(f"{qk}: {json.dumps(v, ensure_ascii=False)}")
            printer.level_down()
            printer.println("},")
        else:
            printer.println(f"{key}: {json.dumps(value, ensure_ascii=False)},")

    if close_object is True:
        printer.level_down()
        printer.println("},")


def associate_by_key(input_list: Sequence[T], key_func: Callable[[T], str]) -> dict[str, T]:
    result = {}
    for item in input_list:
        key = key_func(item)

        if key in result:
            raise RuntimeError(f"duplicate item found with key '{key}'")

        result[key] = item

    return result


def multi_associate_by_key(input_list: Sequence[T], key_func: Callable[[T], list[str]]) -> dict[str, T]:
    result = {}
    for item in input_list:
        keys = key_func(item)

        for key in keys:
            if key in result:
                raise RuntimeError(f"duplicate item found with key '{key}'")

            result[key] = item

    return result


class LogLevel(Enum):
    GLOBAL = 0
    INFO = 1
    WARN = 2
    ERROR = 3


class IndentingPrinter:
    def __init__(
        self,
        output: TextIO | Console,
        initial_offset: int = 0,
        spaces_per_level: int = 2,
        log_level: LogLevel = LogLevel.GLOBAL,
        output_for_github: bool = False,
    ):
        if isinstance(output, Console):
            self._console = output
            self._writer = self._console.file
        else:
            no_color = output_for_github
            width = (
                110 if output_for_github else 9999
            )  # set a ridiculous high width for the normal case, otherwise rich will try to wrap lines
            self._console = Console(file=output, no_color=no_color, width=width)
            self._writer = output

        self._initial_offset = " " * initial_offset
        self._level = 0
        self._spaces_per_level = spaces_per_level
        self._indented_line = False
        self._log_level = log_level
        self._output_for_github = output_for_github

    @property
    def spaces_per_level(self) -> int:
        return self._spaces_per_level

    @property
    def console(self) -> Console:
        return self._console

    @property
    def writer(self) -> TextIO:
        return self._writer  # type: ignore

    @property
    def current_indentation(self) -> str:
        return self._initial_offset + " " * (self._level * self._spaces_per_level)

    def print(self, text: str = "", highlight: bool = False, soft_wrap: bool = False) -> None:
        lines = text.splitlines(keepends=True)
        if len(lines) > 0:
            for line in lines:
                self._print_indentation()

                if line.endswith("\n"):
                    self._console.print(line[:-1], end="", highlight=highlight, soft_wrap=soft_wrap)
                    self.print_line_break()
                else:
                    self._console.print(line, end="", highlight=highlight, soft_wrap=soft_wrap)

    def println(self, text: str = "", highlight: bool = False, soft_wrap: bool = False) -> None:
        self.print(text, highlight=highlight, soft_wrap=soft_wrap)
        self.print_line_break()

    def print_line_break(self) -> None:
        self._console.print("")
        self._indented_line = False

    def _print_indentation(self) -> None:
        if not self._indented_line:
            self._console.print(self.current_indentation, end="")
            self._indented_line = True

    def _is_logging_enabled(self, level: int, global_fn: Callable[[], bool]) -> bool:
        match self._log_level:
            case LogLevel.GLOBAL:
                return global_fn()

            case _:
                return self._log_level.value <= level

    def print_info(self, msg: str) -> None:
        if self._is_logging_enabled(1, is_info_enabled):
            _print_message(msg, "green", "Info", self._console, "+" if self._output_for_github else None)

    def is_info_enabled(self) -> bool:
        return self._is_logging_enabled(1, is_info_enabled)

    def print_warn(self, msg: str) -> None:
        if self._is_logging_enabled(2, lambda: True):
            _print_message(msg, "yellow", "Warning", self._console, "!" if self._output_for_github else None)

    def print_error(self, msg: str) -> None:
        if self._is_logging_enabled(3, lambda: True):
            _print_message(msg, "red", "Error", self._console, "-" if self._output_for_github else None)

    def level_up(self) -> None:
        self._level += 1

    def level_down(self) -> None:
        if self._level == 0:
            raise RuntimeError("tried to call level_down on level 0")

        self._level -= 1


async def run_command(cmd: str, *args: str, **kwargs) -> tuple[int, str, str]:
    import asyncio

    process = await asyncio.create_subprocess_exec(
        cmd, *args, **kwargs, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )

    stdout, stderr = await process.communicate()
    return process.returncode, stdout.decode("utf-8"), stderr.decode("utf-8")  # type: ignore


def _strip_trailing_newline(data: str) -> str:
    return data.removesuffix("\n")


def run_command_sync(cmd: str, *args: str) -> tuple[int, str, str]:
    """
    Runs a command with the given arguments, without involving a shell.

    Arguments are handed to the process verbatim, so values originating from configuration
    can never be interpreted as shell syntax.

    If the command can not be executed (e.g. it is not installed), the exit status 127 of a
    shell is returned together with the error as stderr, instead of raising an exception.

    :return: a tuple of (returncode, stdout, stderr)
    """
    import subprocess

    try:
        process = subprocess.run([cmd, *args], capture_output=True, text=True, check=False)  # noqa: S603
    except OSError as ex:
        return 127, "", f"failed to execute '{cmd}': {ex}"

    # strip a single trailing newline from each stream, matching the previous shell based behaviour
    return (
        process.returncode,
        _strip_trailing_newline(process.stdout),
        _strip_trailing_newline(process.stderr),
    )


_jsonnet_import_root: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "otterdog_jsonnet_import_root", default=None
)


class restrict_jsonnet_imports:  # noqa: N801
    """Context manager confining jsonnet imports to a directory tree.

    While active, jsonnet_evaluate_file / jsonnet_evaluate_snippet install an
    import_callback that rejects any import (absolute or relative) whose
    real path resolves outside ``base_dir`` and outside the default
    configuration packaged with otterdog. The restriction propagates
    transparently across ``await`` boundaries via a ``ContextVar``.

    Legitimate org configurations only import from the vendored template
    directory under ``org_dir`` (e.g. ``vendor/<template-repo>/...``) or
    the default configuration packaged with otterdog, so
    scoping imports to the org config directory matches the expected
    operational layout. The canonical pattern when invoking an operation
    that may evaluate jsonnet is::

        try:
            with restrict_jsonnet_imports(org_config.jsonnet_config.org_dir):
                result = await operation.execute(org_config)
            output_for_user = output.getvalue()
        except Exception as ex:
            self.logger.exception("...", exc_info=ex)
            # prefer a friendly user-facing message over the raw evaluator
            # output; full diagnostics stay in the server log.
            output_for_user = "Generic failure message."

    For direct ``jsonnet_evaluate_file`` / ``jsonnet_evaluate_snippet`` calls,
    prefer passing ``import_base_dir=...`` explicitly instead of relying on
    the surrounding context.
    """

    def __init__(self, base_dir: str) -> None:
        self._base_dir = base_dir
        self._token: contextvars.Token[str | None] | None = None

    def __enter__(self) -> Self:
        self._token = _jsonnet_import_root.set(self._base_dir)
        return self

    def __exit__(self, *exc: object) -> None:
        if self._token is not None:
            _jsonnet_import_root.reset(self._token)
            self._token = None


# The default configuration packaged with otterdog, used by the organizations without a base template. Jsonnet searches
# imports in the directory containing the otterdog package, so that their configuration imports it as
# 'otterdog/resources/defaults/otterdog-defaults.libsonnet', with any installation of otterdog.
_JSONNET_LIBRARY_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
PACKAGED_DEFAULTS_IMPORT_DIR = "otterdog/resources/defaults"
PACKAGED_DEFAULTS_DIR = os.path.join(_JSONNET_LIBRARY_DIR, PACKAGED_DEFAULTS_IMPORT_DIR)


def _make_jsonnet_import_callback(allowed_root: str) -> Callable[[str, str], tuple[str, str | None]]:
    real_roots = (os.path.realpath(allowed_root), PACKAGED_DEFAULTS_DIR)

    def callback(base: str, rel: str) -> tuple[str, str | None]:
        candidate = rel if os.path.isabs(rel) else os.path.join(base, rel)
        # a callback replaces the library search of jsonnet, see _jsonnet_kwargs
        library = os.path.join(_JSONNET_LIBRARY_DIR, rel)
        if not os.path.isfile(candidate) and os.path.isfile(library):
            candidate = library
        # resolve symlinks and ".." traversal before the containment check
        resolved = os.path.realpath(candidate)
        if not any(Path(resolved).is_relative_to(root) for root in real_roots):
            raise RuntimeError(f"import of '{rel}' is not allowed")
        with open(resolved, "rb") as f:
            return resolved, f.read().decode("utf-8")

    return callback


def _jsonnet_kwargs(import_base_dir: str | None) -> dict[str, Any]:
    base = import_base_dir if import_base_dir is not None else _jsonnet_import_root.get()
    if base is None:
        return {"jpathdir": [_JSONNET_LIBRARY_DIR]}
    return {"import_callback": _make_jsonnet_import_callback(base)}


def jsonnet_evaluate_file(file: str, import_base_dir: str | None = None) -> dict[str, Any]:
    import rjsonnet

    _logger.trace("evaluating jsonnet file '%s'", file)

    try:
        return json.loads(rjsonnet.evaluate_file(file, **_jsonnet_kwargs(import_base_dir)))
    except Exception as ex:
        raise RuntimeError(f"failed to evaluate jsonnet file: {ex!s}") from ex


def jsonnet_evaluate_snippet(snippet: str, import_base_dir: str | None = None) -> dict[str, Any]:
    import rjsonnet

    _logger.trace("evaluating jsonnet snippet '%s'", snippet)

    try:
        return json.loads(rjsonnet.evaluate_snippet("", snippet, **_jsonnet_kwargs(import_base_dir)))
    except Exception as ex:
        raise RuntimeError(f"failed to evaluate snippet: {ex!s}") from ex


def get_or_default(namespace: Namespace, key: str, default: T) -> T:
    if namespace.__contains__(key):
        return namespace.__getattribute__(key)
    else:
        return default


def escape_value(value: str) -> str:
    """
    Escapes a value that is followed by normal text in a message printed as rich markup.

    Like `rich.markup.escape`, but without doubling a single backslash at the end, which is only needed in front of a
    bracket.
    """
    escaped = escape(value)
    return escaped[:-1] if value.endswith("\\") and not value.endswith("\\\\") else escaped


def snake_to_camel_case(string: str) -> str:
    result = re.sub(r"[_\-]+", " ", string).title().replace(" ", "")
    return result[0].lower() + result[1:]


def snake_to_normal_case(string: str) -> str:
    result = re.sub(r"[_\-]+", " ", string).title()
    return result[0] + result[1:]


def camel_to_snake_case(string: str) -> str:
    string = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", string)
    string = re.sub("__([A-Z])", r"_\1", string)
    string = re.sub("([a-z0-9])([A-Z])", r"\1_\2", string)
    return string.lower()


def is_local_template(base_template: str) -> bool:
    """A base template is either a url of a file in a GitHub repository, or the path to a local file."""
    return "://" not in base_template


def parse_template_url(url: str) -> tuple[str, str, str]:
    parts = urlparse(url)

    if parts.netloc != "github.com":
        raise ValueError(f"only github.com is supported for template urls: {parts.netloc}")

    repo_url = f"{parts.scheme}://{parts.netloc}{parts.path}"

    matcher = re.match(r"([^@]+)(@(.*))?", parts.fragment)
    if matcher is None:
        raise ValueError(f"failed to parse file from template url: {url}")

    file = matcher.group(1)
    ref = matcher.group(3)

    if ref is None:
        raise ValueError(f"failed to parse ref from template url: {url}")

    return repo_url, file, ref


def parse_github_url(url: str) -> tuple[str, str]:
    pattern = re.compile(r"https://github.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)")
    m = pattern.match(url)
    if m is None:
        raise ValueError(f"unexpected GitHub url '{url}'")
    else:
        return m.group(1), m.group(2)


def is_ghsa_repo(repo_name: str) -> bool:
    """
    Returns True if the given repo_name is considered to be a repo created for a GitHub security advisory.

    Pattern: <regular repo name>-ghsa-xxxx-xxxx-xxxx
    """
    return re.match(".*-ghsa(-[23456789cfghjmpqrvwx]{4}){3}", repo_name) is not None


def strip_trailing_commas(lines: list[str]) -> list[str]:
    return [line.rstrip(",") for line in lines]


def sort_jsonnet(lines: list[str]) -> list[str]:
    ast: list[tuple[str, Any]] = []
    object_stack = [ast]

    for line in lines:
        trimmed_line = line.rstrip().rstrip(",")
        if trimmed_line.endswith(("{", "[")):
            current_node: list[tuple[str, Any]] = []
            object_stack[-1].append((line, current_node))
            object_stack.append(current_node)
        elif (trimmed_line.endswith("}") and "{" not in trimmed_line) or (
            trimmed_line.endswith("]") and "[" not in trimmed_line
        ):
            object_stack[-1].append((line, None))
            object_stack.pop()
        else:
            object_stack[-1].append((line, None))

    for node in ast:
        _sort_node(node)

    result: list[str] = []
    for node in ast:
        print_node(node, result)
    return result


def _sort_node(node):
    _line, context = node

    if context is not None:
        last = context.pop()
        context.sort()
        context.append(last)
        for next_node in context:
            _sort_node(next_node)


def print_node(node, result):
    line, context = node

    result.append(line)
    if context is not None:
        for next_node in context:
            print_node(next_node, result)


def get_approval() -> bool:
    answer = input()
    if answer != "yes" and answer != "y":
        return False
    else:
        return True


class PrettyFormatter:
    def __init__(self, spaces_per_level: int = 2, key_align: int = -1):
        self.types: dict[str, Any] = {}
        self.htchar = " " * spaces_per_level
        self.lfchar = "\n"
        self.key_align = key_align
        self.indent = 0
        self.set_formatter(object, self.__class__._format_object)
        self.set_formatter(dict, self.__class__._format_dict)
        self.set_formatter(list, self.__class__._format_list)
        self.set_formatter(tuple, self.__class__._format_tuple)

    def set_formatter(self, obj, callback):
        self.types[obj] = callback

    def format(self, value, **args):
        for key, val in args.items():
            setattr(self, key, val)
        formatter = self.types[type(value) if type(value) in self.types else object]
        return formatter(self, value, self.indent)

    def _format_object(self, value, indent):
        if isinstance(value, str):
            if "\n" in value:
                return '"""\n' + value + '"""'

        return json.dumps(value, ensure_ascii=False)

    def _format_dict(self, value, indent):
        if len(value) == 0:
            return "{}"

        key_align = max(len(repr(x)) for x in value) + 1 if self.key_align == -1 else self.key_align

        items = [
            self.lfchar
            + self.htchar * (indent + 1)
            + repr(key).ljust(key_align)
            + ": "
            + (self.types[type(value[key]) if type(value[key]) in self.types else object])(self, value[key], indent + 1)
            for key in sorted(value)
        ]
        return "{%s}" % (",".join(items) + self.lfchar + self.htchar * indent)

    def _format_list(self, value, indent):
        items = [
            self.lfchar
            + self.htchar * (indent + 1)
            + (self.types[type(item) if type(item) in self.types else object])(self, item, indent + 1)
            for item in value
        ]
        if len(items) == 0:
            return "[]"
        else:
            return "[%s]" % (",".join(items) + self.lfchar + self.htchar * indent)

    def _format_tuple(self, value, indent):
        items = [
            self.lfchar
            + self.htchar * (indent + 1)
            + (self.types[type(item) if type(item) in self.types else object])(self, item, indent + 1)
            for item in value
        ]
        return "(%s)" % (",".join(items) + self.lfchar + self.htchar * indent)


def query_json(expr: str, data: Mapping[str, Any]) -> Any:
    """
    Evaluates a jsonata expression on the given dictionary.
    """
    from jsonata import Jsonata  # type: ignore

    return Jsonata.jsonata(expr).evaluate(data)


def deep_merge_dict(source: dict[str, Any], destination: dict[str, Any]):
    for key, value in source.items():
        if isinstance(value, dict):
            # get node or create one
            node = destination.setdefault(key, {})
            deep_merge_dict(value, node)
        else:
            destination[key] = value

    return destination


def format_date_for_csv(iso_date_str: str) -> str:
    if iso_date_str is None:
        return ""
    date_obj = datetime.fromisoformat(iso_date_str)
    return date_obj.strftime("%Y-%m-%d %H:%M:%S")


def days_since(iso_date_str: str, now: datetime) -> str:
    if iso_date_str is None:
        return ""
    then = datetime.fromisoformat(iso_date_str)
    days = (now - then).days
    return str(days)


def debug_times(category: str):
    import functools
    import inspect

    def decorator_timed(func):
        # asyncio.iscoroutinefunction is deprecated since Python 3.14 and removed in Python 3.16
        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def wrapper_timed(*args, **kwargs):
                start = datetime.now(UTC)
                _logger.debug(f"{category}: starting ...")
                value = await func(*args, **kwargs)
                end = datetime.now(UTC)
                _logger.debug(f"{category}: complete after {(end - start).total_seconds()}s")
                return value

            return wrapper_timed
        else:

            @functools.wraps(func)
            def wrapper_timed(*args, **kwargs):
                start = datetime.now(UTC)
                _logger.debug(f"{category}: starting ...")
                value = func(*args, **kwargs)
                end = datetime.now(UTC)
                _logger.debug(f"{category}: complete after {(end - start).total_seconds()}s")
                return value

            return wrapper_timed

    return decorator_timed


@contextlib.asynccontextmanager
async def task_group() -> AsyncIterator[asyncio.TaskGroup]:
    """
    Returns a task group that cancels its remaining tasks once one of them fails, and raises the failure as is,
    like asyncio.gather, rather than in an exception group.
    """
    try:
        async with asyncio.TaskGroup() as group:
            yield group
    except BaseExceptionGroup as error:
        failure = error.exceptions[0]
    else:
        return

    raise failure


def render_chevron(content: str, context: dict[str, Any]) -> str:
    import chevron

    # need to escape ${{ sequences as used at GitHub
    escaped_content = content.replace("${{", "$\\{\\{")
    output = chevron.render(escaped_content, context)
    return output.replace("$\\{\\{", "${{")
