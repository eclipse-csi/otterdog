#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

"""Add the SBOMs that installed Python wheels embed to a CycloneDX JSON SBOM.

``python3 sbom_wheels.py <sbom> <site-packages>``

A wheel can ship the SBOM of what it was built from in ``.dist-info/sboms/`` (PEP 770): cryptography lists its Rust
crates and the OpenSSL it links statically, pydantic-core and rpds-py their Rust crates. Neither cyclonedx-py nor syft
read these files. For each Python package of the SBOM installed in ``<site-packages>``, the components of its embedded
SBOMs are added as dependencies of the package, identified by their package URL so that a component embedded by several
wheels is added once. The installed packages that the SBOM does not list are skipped, e.g. the development tools of the
environment, and so are the other versions it lists, e.g. installed elsewhere in an image. The SBOM is rewritten in
place. An installed package that the SBOM lists under other versions only, an embedded SBOM that is not CycloneDX JSON,
or a component of it without package URL, bom-ref nor name fails: an SBOM that silently lacks them is worse than none.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote


def normalize(name: str) -> str:
    """The normalized name of a Python package (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def embedded_sboms(site_packages: Path) -> dict[str, tuple[str, list[Path]]]:
    """The SBOM files that the packages installed in a directory embed, by normalized name: (version, files)."""
    result: dict[str, tuple[str, list[Path]]] = {}
    for dist_info in sorted(site_packages.glob("*.dist-info")):
        files = sorted(path for path in dist_info.glob("sboms/**/*") if path.is_file())
        if files:
            # the name of the directory is the normalized name and the version, separated by the only "-"
            name, _, version = dist_info.name.removesuffix(".dist-info").partition("-")
            result[normalize(name)] = (version, files)
    return result


def python_packages(bom: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """The Python packages of a SBOM by normalized name: the (version, bom-ref) of their components."""
    result: dict[str, list[tuple[str, str]]] = {}
    for component in bom.get("components", []):
        purl = component.get("purl", "")
        if not purl.startswith("pkg:pypi/") or "bom-ref" not in component:
            continue
        name, _, version = re.split(r"[?#]", purl.removeprefix("pkg:pypi/"), maxsplit=1)[0].partition("@")
        result.setdefault(normalize(unquote(name)), []).append((unquote(version), component["bom-ref"]))
    return result


def add_embedded_sbom(bom: dict[str, Any], parent_ref: str, embedded: dict[str, Any], location: str) -> None:
    """Add the components of an embedded SBOM to a SBOM, as dependencies of the component ``parent_ref``.

    Raises:
        ValueError: if the embedded SBOM is not a CycloneDX SBOM.
    """
    if embedded.get("bomFormat") != "CycloneDX":
        raise ValueError("not a CycloneDX JSON SBOM")

    root = embedded.get("metadata", {}).get("component")
    # the components nested under the root, e.g. the targets of a crate, or under another component are added flat
    components = _flatten([root] if root else []) + _flatten(embedded.get("components", []))
    refs: dict[str, str] = {}
    added: list[str] = []
    for component in components:
        ref = _add_component(bom, component, location)
        if "bom-ref" in component:
            refs[component["bom-ref"]] = ref
        added.append(ref)

    depended_on = set()
    for entry in embedded.get("dependencies", []):
        if entry.get("ref") in refs:
            depends_on = [refs[ref] for ref in entry.get("dependsOn", []) if ref in refs]
            depended_on.update(depends_on)
            _add_dependencies(bom, refs[entry["ref"]], depends_on)

    # the package depends on the root of the embedded SBOM or, without a root, on the components no other one depends on
    _add_dependencies(bom, parent_ref, added[:1] if root else [ref for ref in added if ref not in depended_on])


def _flatten(components: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for component in components:
        result.append(component)
        result.extend(_flatten(component.get("components", [])))
    return result


def _add_component(bom: dict[str, Any], component: dict[str, Any], location: str) -> str:
    """Add a component unless one with the same package URL exists, and return its bom-ref."""
    components = bom.setdefault("components", [])
    purl = component.get("purl")
    if not (purl or component.get("bom-ref") or component.get("name")):
        raise ValueError("a component has no package URL, bom-ref nor name")
    ref = purl or f"{location}#{component.get('bom-ref') or component['name']}"
    existing = next((c for c in components if c.get("bom-ref") == ref or (purl and c.get("purl") == purl)), None)
    if existing is None:
        existing = copy.deepcopy(component)
        existing.pop("components", None)
        existing["bom-ref"] = ref
        components.append(existing)
    occurrences = existing.setdefault("evidence", {}).setdefault("occurrences", [])
    if {"location": location} not in occurrences:
        occurrences.append({"location": location})
    _add_dependencies(bom, existing["bom-ref"], [])
    return existing["bom-ref"]


def _add_dependencies(bom: dict[str, Any], ref: str, depends_on: list[str]) -> None:
    dependencies = bom.setdefault("dependencies", [])
    entry = next((d for d in dependencies if d["ref"] == ref), None)
    if entry is None:
        entry = {"ref": ref, "dependsOn": []}
        dependencies.append(entry)
    entry.setdefault("dependsOn", []).extend(r for r in depends_on if r not in entry["dependsOn"])


def add_wheel_sboms(bom: dict[str, Any], site_packages: Path) -> None:
    """Add the SBOMs embedded in the packages installed in ``site_packages`` that the SBOM lists.

    Raises:
        ValueError: if the SBOM lists an installed package under other versions only, or one embeds an unsupported SBOM.
    """
    packages = python_packages(bom)
    for name, (installed_version, files) in embedded_sboms(site_packages).items():
        listed = packages.get(name, [])
        parent_refs = [ref for version, ref in listed if version == installed_version]
        if listed and not parent_refs:
            versions = ", ".join(sorted(version for version, _ in listed))
            raise ValueError(f"{name} {installed_version} is installed, the SBOM lists {name} {versions}")
        for parent_ref in parent_refs:
            for path in files:
                location = path.relative_to(site_packages).as_posix()
                try:
                    add_embedded_sbom(bom, parent_ref, json.loads(path.read_text()), location)
                except ValueError as exc:
                    raise ValueError(f"{location}: {exc}") from exc


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Add the SBOMs that installed Python wheels embed to an SBOM.")
    parser.add_argument("sbom", type=Path, help="CycloneDX JSON SBOM, rewritten in place")
    parser.add_argument("site_packages", type=Path, help="directory where the Python packages are installed")
    args = parser.parse_args(argv)

    if not args.site_packages.is_dir():
        raise SystemExit(f"{args.site_packages}: not a directory")
    bom = json.loads(args.sbom.read_text())
    try:
        add_wheel_sboms(bom, args.site_packages)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    args.sbom.write_text(json.dumps(bom, indent=2) + "\n")


if __name__ == "__main__":
    main()
