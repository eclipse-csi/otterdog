#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""Add the Go modules compiled into WebAssembly files to a CycloneDX JSON SBOM.

``python3 sbom_go_wasm.py <sbom> <wasm>...``

The playground of the webapp runs jsonnet compiled from Go to WebAssembly
(``otterdog/webapp/static/assets/third_party/js/libjsonnet.wasm``). Neither cyclonedx-npm nor syft list the Go modules
inside it: syft reads the build information of Go only from ELF, Mach-O and PE files, and the Go linker writes no build
information header into WebAssembly, so ``go version -m`` cannot read it either. The list of modules of
runtime/debug.BuildInfo is still embedded between two markers, and the Go version as a plain string.

For each file, the main module, its dependencies and the Go standard library are added as components named the way
syft names those of Go executables, and the root component of the SBOM depends on the main module. A main module built
as ``(devel)`` gets the pseudo-version of the commit it was built from. The SBOM is rewritten in place. A file without
a list of modules, or with no or several Go versions, fails: an SBOM that silently lacks them is worse than none.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

# the markers that cmd/go puts around the module information of a binary (runtime/debug.modinfo)
_MODINFO_START = bytes.fromhex("3077af0c9274080241e1c107e6d618e6")
_MODINFO_END = bytes.fromhex("f932433186182072008242104116d8f2")
_GO_VERSION = re.compile(rb"(?<![\w.])go(1\.\d+(?:\.\d+)?(?:(?:rc|beta)\d+)?)(?![\w.])")
_DEVEL = "(devel)"


@dataclass(frozen=True)
class Module:
    path: str
    version: str | None


@dataclass
class GoBuildInfo:
    go_version: str
    main: Module
    deps: list[Module] = field(default_factory=list)


def read_build_info(data: bytes) -> GoBuildInfo:
    """Read the Go version and the modules embedded in a Go binary.

    Raises:
        ValueError: if the binary holds no list of modules, several, or not exactly one Go version.
    """
    modinfo = _modinfo(data)
    go_version = _go_version(data)
    main, deps, settings = _parse_modinfo(modinfo)
    if main.version in (None, _DEVEL):
        main = Module(main.path, _pseudo_version(settings))

    return GoBuildInfo(go_version, main, deps)


def _modinfo(data: bytes) -> str:
    start = data.find(_MODINFO_START)
    end = data.find(_MODINFO_END, start + len(_MODINFO_START)) if start >= 0 else -1
    if start < 0 or end < 0:
        raise ValueError("no Go module information found")
    if data.find(_MODINFO_START, end) >= 0:
        raise ValueError("several Go module information blocks found")
    return data[start + len(_MODINFO_START) : end].decode()


def _go_version(data: bytes) -> str:
    go_versions = {match.decode() for match in _GO_VERSION.findall(data)}
    if len(go_versions) != 1:
        raise ValueError(f"expected one Go version, found {sorted(go_versions) or 'none'}")
    return go_versions.pop()


def _parse_modinfo(modinfo: str) -> tuple[Module, list[Module], dict[str, str]]:
    """The main module, the dependencies and the build settings of the module information of a binary."""
    main: Module | None = None
    deps: list[Module] = []
    settings: dict[str, str] = {}
    for line in modinfo.splitlines():
        key, _, value = line.partition("\t")
        if key == "build":
            setting, _, setting_value = value.partition("=")
            settings[setting] = setting_value
        elif key == "mod":
            main = _module(value)
        elif key == "dep":
            deps.append(_module(value))
        elif key == "=>":
            # the replacement of the module of the previous line is what was compiled
            if deps:
                deps[-1] = _module(value)
            elif main is not None:
                main = _module(value)

    if main is None:
        raise ValueError("no main module in the Go module information")
    return main, deps, settings


def _module(value: str) -> Module:
    path, _, rest = value.partition("\t")
    return Module(path, rest.partition("\t")[0] or None)


def _pseudo_version(settings: dict[str, str]) -> str | None:
    revision, timestamp = settings.get("vcs.revision"), settings.get("vcs.time")
    if not revision or not timestamp:
        return None
    built = datetime.fromisoformat(timestamp).astimezone(UTC)
    return f"v0.0.0-{built:%Y%m%d%H%M%S}-{revision[:12]}"


def purl(path: str, version: str | None) -> str:
    """The package URL of a Go module, with the slashes of its path kept as namespace separators."""
    result = "pkg:golang/" + "/".join(quote(segment, safe="") for segment in path.split("/"))
    return f"{result}@{quote(version, safe='')}" if version else result


def add_to_bom(bom: dict[str, Any], info: GoBuildInfo, location: str) -> None:
    """Add the modules of a Go binary to a CycloneDX SBOM, as dependencies of its root component."""
    root = bom["metadata"]["component"]["bom-ref"]

    main_ref = _add_component(bom, _module_component(info.main), location)
    dep_refs = [_add_component(bom, _module_component(dep), location) for dep in info.deps]
    stdlib: dict[str, Any] = {
        "type": "library",
        "bom-ref": purl("stdlib", info.go_version),
        "name": "stdlib",
        "version": f"go{info.go_version}",
        "licenses": [{"license": {"id": "BSD-3-Clause"}}],
        "cpe": f"cpe:2.3:a:golang:go:{info.go_version}:-:*:*:*:*:*:*",
        "purl": purl("stdlib", info.go_version),
    }
    stdlib_ref = _add_component(bom, stdlib, location)

    _add_dependencies(bom, root, [main_ref])
    _add_dependencies(bom, main_ref, [*dep_refs, stdlib_ref])
    for ref in [*dep_refs, stdlib_ref]:
        _add_dependencies(bom, ref, [])


def _module_component(module: Module) -> dict[str, Any]:
    component: dict[str, Any] = {"type": "library", "bom-ref": purl(module.path, module.version), "name": module.path}
    if module.version:
        component["version"] = module.version
    component["purl"] = component["bom-ref"]
    return component


def _add_component(bom: dict[str, Any], component: dict[str, Any], location: str) -> str:
    ref = component["bom-ref"]
    components = bom.setdefault("components", [])
    existing = next((c for c in components if c.get("bom-ref") == ref), None)
    if existing is None:
        existing = component
        components.append(existing)
    occurrences = existing.setdefault("evidence", {}).setdefault("occurrences", [])
    if {"location": location} not in occurrences:
        occurrences.append({"location": location})
    return ref


def _add_dependencies(bom: dict[str, Any], ref: str, depends_on: list[str]) -> None:
    dependencies = bom.setdefault("dependencies", [])
    entry = next((d for d in dependencies if d["ref"] == ref), None)
    if entry is None:
        entry = {"ref": ref, "dependsOn": []}
        dependencies.append(entry)
    entry.setdefault("dependsOn", []).extend(r for r in depends_on if r not in entry["dependsOn"])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Add the Go modules compiled into WebAssembly files to an SBOM.")
    parser.add_argument("sbom", type=Path, help="CycloneDX JSON SBOM, rewritten in place")
    parser.add_argument("wasm", type=Path, nargs="+", help="WebAssembly files compiled from Go")
    args = parser.parse_args(argv)

    bom = json.loads(args.sbom.read_text())
    for wasm in args.wasm:
        try:
            info = read_build_info(wasm.read_bytes())
        except ValueError as exc:
            raise SystemExit(f"{wasm}: {exc}") from exc
        add_to_bom(bom, info, wasm.as_posix())
    args.sbom.write_text(json.dumps(bom, indent=2) + "\n")


if __name__ == "__main__":
    main()
