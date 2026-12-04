#  *******************************************************************************
#  Copyright (c) 2026 Eclipse Foundation and others.
#  This program and the accompanying materials are made available
#  under the terms of the Eclipse Public License 2.0
#  which is available at http://www.eclipse.org/legal/epl-v20.html
#  SPDX-License-Identifier: EPL-2.0
#  *******************************************************************************

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

_ROOT_DIR = Path(__file__).parent.parent

# the script lives next to the other SBOM tools, outside of any package
_spec = importlib.util.spec_from_file_location("sbom_wheels", _ROOT_DIR / "docker/sbom/sbom_wheels.py")
assert _spec is not None
assert _spec.loader is not None
sbom_wheels = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = sbom_wheels
_spec.loader.exec_module(sbom_wheels)

_OPENSSL = {"type": "library", "name": "openssl", "version": "3.6.0", "purl": "pkg:generic/openssl@3.6.0"}


def _crate(name: str, version: str) -> dict:
    return {
        "type": "library",
        "bom-ref": f"{name} {version}",
        "name": name,
        "version": version,
        "purl": f"pkg:cargo/{name}@{version}",
    }


def _rust_sbom(root: dict, crates: list[dict], edges: dict[str, list[str]]) -> dict:
    """An SBOM like those of cargo-cyclonedx, whose bom-refs are not package URLs."""
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": root},
        "components": crates,
        "dependencies": [{"ref": ref, "dependsOn": depends_on} for ref, depends_on in edges.items()],
    }


_CRYPTOGRAPHY_RUST = _rust_sbom(
    _crate("cryptography-rust", "0.50.1"),
    [_crate("pyo3", "0.27.0"), _crate("libc", "0.2.170")],
    {"cryptography-rust 0.50.1": ["pyo3 0.27.0"], "pyo3 0.27.0": ["libc 0.2.170"], "libc 0.2.170": []},
)
_CRYPTOGRAPHY_C = {"bomFormat": "CycloneDX", "specVersion": "1.5", "components": [_OPENSSL]}
_RPDS = _rust_sbom(
    _crate("rpds-py", "2026.6.3"),
    [_crate("pyo3", "0.27.0")],
    {"rpds-py 2026.6.3": ["pyo3 0.27.0"], "pyo3 0.27.0": []},
)


def _site_packages(tmp_path: Path, packages: dict[str, dict[str, dict]]) -> Path:
    """A site-packages directory with a .dist-info directory per package, holding the given SBOMs."""
    site_packages = tmp_path / "site-packages"
    for dist, sboms in packages.items():
        dist_info = site_packages / f"{dist}.dist-info"
        dist_info.mkdir(parents=True)
        (dist_info / "METADATA").write_text("Metadata-Version: 2.4\n")
        for name, sbom in sboms.items():
            (dist_info / "sboms").mkdir(exist_ok=True)
            (dist_info / "sboms" / name).write_text(json.dumps(sbom))
    return site_packages


def _bom(*packages: str) -> dict:
    """An SBOM like those of cyclonedx-py, without a root component."""
    refs = [f"requirements-L{line}" for line in range(1, len(packages) + 1)]
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "components": [
            {"bom-ref": ref, "name": purl.split("/")[1].split("@")[0], "purl": purl}
            for ref, purl in zip(refs, packages, strict=True)
        ],
        "dependencies": [{"ref": ref} for ref in refs],
    }


def _installed(tmp_path: Path) -> Path:
    return _site_packages(
        tmp_path,
        {
            "cryptography-50.0.1": {
                "cryptography-rust.cyclonedx.json": _CRYPTOGRAPHY_RUST,
                "sbom.json": _CRYPTOGRAPHY_C,
            },
            "rpds_py-2026.6.3": {"rpds-py.cyclonedx.json": _RPDS},
            "click-8.3.0": {},
        },
    )


def test_add_wheel_sboms(tmp_path):
    bom = _bom("pkg:pypi/cryptography@50.0.1", "pkg:pypi/rpds-py@2026.6.3", "pkg:pypi/click@8.3.0")

    sbom_wheels.add_wheel_sboms(bom, _installed(tmp_path))

    rust_root, pyo3, libc = "pkg:cargo/cryptography-rust@0.50.1", "pkg:cargo/pyo3@0.27.0", "pkg:cargo/libc@0.2.170"
    openssl, rpds_root = "pkg:generic/openssl@3.6.0", "pkg:cargo/rpds-py@2026.6.3"
    components = {component["bom-ref"]: component for component in bom["components"]}
    assert list(components) == [
        "requirements-L1",
        "requirements-L2",
        "requirements-L3",
        rust_root,
        pyo3,
        libc,
        openssl,
        rpds_root,
    ]
    # the embedded components keep their data, with their package URL as bom-ref
    assert components[openssl] == {
        **_OPENSSL,
        "bom-ref": openssl,
        "evidence": {"occurrences": [{"location": "cryptography-50.0.1.dist-info/sboms/sbom.json"}]},
    }
    # a component that several wheels embed is added once
    assert components[pyo3]["evidence"]["occurrences"] == [
        {"location": "cryptography-50.0.1.dist-info/sboms/cryptography-rust.cyclonedx.json"},
        {"location": "rpds_py-2026.6.3.dist-info/sboms/rpds-py.cyclonedx.json"},
    ]
    dependencies = {entry["ref"]: entry.get("dependsOn", []) for entry in bom["dependencies"]}
    assert dependencies == {
        "requirements-L1": [rust_root, openssl],
        "requirements-L2": [rpds_root],
        "requirements-L3": [],
        rust_root: [pyo3],
        pyo3: [libc],
        libc: [],
        openssl: [],
        rpds_root: [pyo3],
    }


def test_add_wheel_sboms_skips_the_packages_that_the_sbom_does_not_list(tmp_path):
    bom = _bom("pkg:pypi/click@8.3.0")

    sbom_wheels.add_wheel_sboms(bom, _installed(tmp_path))

    assert bom == _bom("pkg:pypi/click@8.3.0")


def test_add_wheel_sboms_matches_normalized_names_and_package_urls_with_qualifiers(tmp_path):
    site_packages = _site_packages(tmp_path, {"pydantic_core-2.50.5": {"sbom.json": _CRYPTOGRAPHY_C}})
    # syft adds qualifiers to the package URLs of the packages it finds
    bom = _bom("pkg:pypi/Pydantic.Core@2.50.5?package-id=1a2b")

    sbom_wheels.add_wheel_sboms(bom, site_packages)

    assert [component["bom-ref"] for component in bom["components"]] == ["requirements-L1", "pkg:generic/openssl@3.6.0"]


def test_add_wheel_sboms_skips_the_other_versions_of_a_package(tmp_path):
    # e.g. another installation of the package in the image, outside of the environment
    bom = _bom("pkg:pypi/cryptography@49.0.0", "pkg:pypi/cryptography@50.0.1")
    site_packages = _site_packages(tmp_path, {"cryptography-50.0.1": {"sbom.json": _CRYPTOGRAPHY_C}})

    sbom_wheels.add_wheel_sboms(bom, site_packages)

    dependencies = {entry["ref"]: entry.get("dependsOn", []) for entry in bom["dependencies"]}
    assert dependencies["requirements-L1"] == []
    assert dependencies["requirements-L2"] == ["pkg:generic/openssl@3.6.0"]


def test_add_wheel_sboms_reuses_a_component_with_the_same_package_url(tmp_path):
    bom = _bom("pkg:pypi/cryptography@50.0.1")
    bom["components"].append({"bom-ref": "openssl-from-elsewhere", **_OPENSSL})
    site_packages = _site_packages(tmp_path, {"cryptography-50.0.1": {"sbom.json": _CRYPTOGRAPHY_C}})

    sbom_wheels.add_wheel_sboms(bom, site_packages)

    assert [component["bom-ref"] for component in bom["components"]] == ["requirements-L1", "openssl-from-elsewhere"]
    assert bom["dependencies"][0] == {"ref": "requirements-L1", "dependsOn": ["openssl-from-elsewhere"]}


def test_add_wheel_sboms_flattens_nested_components_and_keeps_those_without_package_url(tmp_path):
    nested = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "components": [{**_OPENSSL, "bom-ref": "ssl", "components": [{"type": "file", "bom-ref": "cfg", "name": "x"}]}],
        "dependencies": [{"ref": "ssl", "dependsOn": ["cfg"]}],
    }
    site_packages = _site_packages(tmp_path, {"cryptography-50.0.1": {"sbom.json": nested}})
    bom = _bom("pkg:pypi/cryptography@50.0.1")

    sbom_wheels.add_wheel_sboms(bom, site_packages)

    file_ref = "cryptography-50.0.1.dist-info/sboms/sbom.json#cfg"
    components = {component["bom-ref"]: component for component in bom["components"]}
    assert list(components) == ["requirements-L1", "pkg:generic/openssl@3.6.0", file_ref]
    assert "components" not in components["pkg:generic/openssl@3.6.0"]
    dependencies = {entry["ref"]: entry.get("dependsOn", []) for entry in bom["dependencies"]}
    assert dependencies["pkg:generic/openssl@3.6.0"] == [file_ref]
    assert dependencies["requirements-L1"] == ["pkg:generic/openssl@3.6.0"]


def test_add_wheel_sboms_keeps_the_components_nested_under_the_root(tmp_path):
    # cargo-cyclonedx nests the targets of a crate under it, and a native library can be nested the same way
    root = {**_crate("cryptography-rust", "0.50.1"), "components": [{**_OPENSSL, "bom-ref": "ssl"}]}
    embedded = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": root},
        "dependencies": [{"ref": "cryptography-rust 0.50.1", "dependsOn": ["ssl"]}],
    }
    site_packages = _site_packages(tmp_path, {"cryptography-50.0.1": {"sbom.json": embedded}})
    bom = _bom("pkg:pypi/cryptography@50.0.1")

    sbom_wheels.add_wheel_sboms(bom, site_packages)

    rust_root, openssl = "pkg:cargo/cryptography-rust@0.50.1", "pkg:generic/openssl@3.6.0"
    assert [component["bom-ref"] for component in bom["components"]] == ["requirements-L1", rust_root, openssl]
    dependencies = {entry["ref"]: entry.get("dependsOn", []) for entry in bom["dependencies"]}
    assert dependencies == {"requirements-L1": [rust_root], rust_root: [openssl], openssl: []}


@pytest.mark.parametrize(
    ("installed", "message"),
    [
        (
            {"cryptography-50.0.2": {"sbom.json": _CRYPTOGRAPHY_C}},
            "cryptography 50.0.2 is installed, the SBOM lists cryptography 50.0.1",
        ),
        (
            {"cryptography-50.0.1": {"sbom.spdx.json": {"spdxVersion": "SPDX-2.3"}}},
            "cryptography-50.0.1.dist-info/sboms/sbom.spdx.json: not a CycloneDX JSON SBOM",
        ),
        (
            {"cryptography-50.0.1": {"sbom.json": {"bomFormat": "CycloneDX", "components": [{"type": "library"}]}}},
            "cryptography-50.0.1.dist-info/sboms/sbom.json: a component has no package URL, bom-ref nor name",
        ),
    ],
    ids=["other-version", "not-cyclonedx", "anonymous-component"],
)
def test_add_wheel_sboms_fails(tmp_path, installed, message):
    bom = _bom("pkg:pypi/cryptography@50.0.1")
    site_packages = _site_packages(tmp_path, installed)

    with pytest.raises(ValueError, match=re.escape(message)):
        sbom_wheels.add_wheel_sboms(bom, site_packages)


def test_main(tmp_path):
    sbom = tmp_path / "bom.json"
    sbom.write_text(json.dumps(_bom("pkg:pypi/cryptography@50.0.1")))

    sbom_wheels.main([str(sbom), str(_installed(tmp_path))])

    purls = [component.get("purl") for component in json.loads(sbom.read_text())["components"]]
    assert "pkg:generic/openssl@3.6.0" in purls


def test_main_fails_and_leaves_the_sbom_unchanged(tmp_path):
    sbom = tmp_path / "bom.json"
    sbom.write_text(json.dumps(_bom("pkg:pypi/cryptography@50.0.0")))
    site_packages = _installed(tmp_path)

    with pytest.raises(SystemExit, match=re.escape("cryptography 50.0.1 is installed, the SBOM lists cryptography")):
        sbom_wheels.main([str(sbom), str(site_packages)])
    assert json.loads(sbom.read_text()) == _bom("pkg:pypi/cryptography@50.0.0")


def test_main_fails_without_site_packages(tmp_path):
    sbom = tmp_path / "bom.json"
    sbom.write_text(json.dumps(_bom()))

    with pytest.raises(SystemExit, match="not a directory"):
        sbom_wheels.main([str(sbom), str(tmp_path / "missing")])
