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
_PLAYGROUND_WASM = _ROOT_DIR / "otterdog/webapp/static/assets/third_party/js/libjsonnet.wasm"

# the script lives next to the Dockerfile that runs it, outside of any package
_spec = importlib.util.spec_from_file_location("sbom_go_wasm", _ROOT_DIR / "docker/sbom/sbom_go_wasm.py")
assert _spec is not None
assert _spec.loader is not None
sbom_go_wasm = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = sbom_go_wasm
_spec.loader.exec_module(sbom_go_wasm)

_START = bytes.fromhex("3077af0c9274080241e1c107e6d618e6")
_END = bytes.fromhex("f932433186182072008242104116d8f2")

_MODINFO = (
    "path\texample.com/tool/cmd/wasm\n"
    "mod\texample.com/tool\t(devel)\t\n"
    "dep\tgopkg.in/yaml.v2\tv2.2.7\th1:abc=\n"
    "dep\texample.com/old\tv1.0.0\th1:def=\n"
    "=>\texample.com/new\tv1.1.0+incompatible\th1:ghi=\n"
    "build\tGOOS=js\n"
    "build\tvcs.revision=ad3c7ee930bad7da24aec4de48cd493b9a5efb52\n"
    "build\tvcs.time=2023-04-17T16:51:17Z\n"
)


def _binary(modinfo: str = _MODINFO, go_versions: tuple[str, ...] = ("go1.20.3", "go1.20.3")) -> bytes:
    versions = b"".join(b"\x00\x01" + version.encode() + b"\x00" for version in go_versions)
    return b"\x00asm\x01junk" + versions + b"\x02" + _START + modinfo.encode() + _END + b"\x03rest go1.x"


def _bom() -> dict:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "metadata": {"component": {"bom-ref": "root@1.0.0", "name": "root"}},
        "components": [{"bom-ref": "root@1.0.0|a@1.0.0", "name": "a"}],
        "dependencies": [{"ref": "root@1.0.0", "dependsOn": ["root@1.0.0|a@1.0.0"]}],
    }


def test_read_build_info():
    info = sbom_go_wasm.read_build_info(_binary())

    assert info.go_version == "1.20.3"
    # a main module built from a checkout gets the pseudo-version of its commit, like syft does for Go executables
    assert info.main == sbom_go_wasm.Module("example.com/tool", "v0.0.0-20230417165117-ad3c7ee930ba")
    assert info.deps == [
        sbom_go_wasm.Module("gopkg.in/yaml.v2", "v2.2.7"),
        sbom_go_wasm.Module("example.com/new", "v1.1.0+incompatible"),
    ]


def test_read_build_info_keeps_main_module_version():
    modinfo = "path\texample.com/tool\nmod\texample.com/tool\tv1.2.3\th1:abc=\n"

    info = sbom_go_wasm.read_build_info(_binary(modinfo))

    assert info.main == sbom_go_wasm.Module("example.com/tool", "v1.2.3")
    assert info.deps == []


def test_read_build_info_without_vcs_leaves_main_module_unversioned():
    modinfo = "path\texample.com/tool\nmod\texample.com/tool\t(devel)\t\n"

    assert sbom_go_wasm.read_build_info(_binary(modinfo)).main == sbom_go_wasm.Module("example.com/tool", None)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\x00asm go1.20.3 no module information", "no Go module information found"),
        (_START + b"mod\tx\tv1\t\n", "no Go module information found"),
        (_binary() + _START + _END, "several Go module information blocks found"),
        (_binary(go_versions=()), "expected one Go version, found none"),
        (_binary(go_versions=("go1.20.3", "go1.21.0")), "expected one Go version, found ['1.20.3', '1.21.0']"),
        (_binary("path\texample.com/tool\n"), "no main module in the Go module information"),
    ],
    ids=["no-markers", "no-end-marker", "several-blocks", "no-go-version", "several-go-versions", "no-main-module"],
)
def test_read_build_info_fails(data, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        sbom_go_wasm.read_build_info(data)


@pytest.mark.parametrize(
    ("path", "version", "expected"),
    [
        ("gopkg.in/yaml.v2", "v2.2.7", "pkg:golang/gopkg.in/yaml.v2@v2.2.7"),
        ("github.com/cli/cli/v2", "v2.63.0", "pkg:golang/github.com/cli/cli/v2@v2.63.0"),
        ("example.com/new", "v1.1.0+incompatible", "pkg:golang/example.com/new@v1.1.0%2Bincompatible"),
        ("stdlib", "1.20.3", "pkg:golang/stdlib@1.20.3"),
        ("example.com/tool", None, "pkg:golang/example.com/tool"),
    ],
)
def test_purl(path, version, expected):
    assert sbom_go_wasm.purl(path, version) == expected


def test_add_to_bom():
    bom = _bom()

    sbom_go_wasm.add_to_bom(bom, sbom_go_wasm.read_build_info(_binary()), "assets/libtool.wasm")

    main = "pkg:golang/example.com/tool@v0.0.0-20230417165117-ad3c7ee930ba"
    yaml = "pkg:golang/gopkg.in/yaml.v2@v2.2.7"
    new = "pkg:golang/example.com/new@v1.1.0%2Bincompatible"
    stdlib = "pkg:golang/stdlib@1.20.3"
    components = {component["bom-ref"]: component for component in bom["components"]}
    assert list(components) == ["root@1.0.0|a@1.0.0", main, yaml, new, stdlib]
    assert components[yaml] == {
        "type": "library",
        "bom-ref": yaml,
        "name": "gopkg.in/yaml.v2",
        "version": "v2.2.7",
        "purl": yaml,
        "evidence": {"occurrences": [{"location": "assets/libtool.wasm"}]},
    }
    assert components[stdlib]["version"] == "go1.20.3"
    assert components[stdlib]["cpe"] == "cpe:2.3:a:golang:go:1.20.3:-:*:*:*:*:*:*"
    assert components[stdlib]["licenses"] == [{"license": {"id": "BSD-3-Clause"}}]
    assert bom["dependencies"] == [
        {"ref": "root@1.0.0", "dependsOn": ["root@1.0.0|a@1.0.0", main]},
        {"ref": main, "dependsOn": [yaml, new, stdlib]},
        {"ref": yaml, "dependsOn": []},
        {"ref": new, "dependsOn": []},
        {"ref": stdlib, "dependsOn": []},
    ]


def test_add_to_bom_shares_the_modules_of_several_files():
    bom = _bom()
    info = sbom_go_wasm.read_build_info(_binary())

    sbom_go_wasm.add_to_bom(bom, info, "a.wasm")
    sbom_go_wasm.add_to_bom(bom, info, "b.wasm")

    refs = [component["bom-ref"] for component in bom["components"]]
    assert len(refs) == len(set(refs)) == 5
    assert all(
        component["evidence"]["occurrences"] == [{"location": "a.wasm"}, {"location": "b.wasm"}]
        for component in bom["components"][1:]
    )
    assert len(bom["dependencies"]) == len({entry["ref"] for entry in bom["dependencies"]}) == 5


def test_main(tmp_path):
    sbom = tmp_path / "bom.json"
    sbom.write_text(json.dumps(_bom()))
    wasm = tmp_path / "libtool.wasm"
    wasm.write_bytes(_binary())

    sbom_go_wasm.main([str(sbom), str(wasm)])

    purls = [component.get("purl") for component in json.loads(sbom.read_text())["components"]]
    assert "pkg:golang/gopkg.in/yaml.v2@v2.2.7" in purls


def test_main_fails_without_module_information(tmp_path):
    sbom = tmp_path / "bom.json"
    sbom.write_text(json.dumps(_bom()))
    wasm = tmp_path / "other.wasm"
    wasm.write_bytes(b"\x00asm")

    with pytest.raises(SystemExit, match=re.escape("other.wasm: no Go module information found")):
        sbom_go_wasm.main([str(sbom), str(wasm)])
    assert json.loads(sbom.read_text()) == _bom()


def test_playground_wasm():
    # the file is rebuilt now and then: check what the SBOM needs, not its exact modules
    info = sbom_go_wasm.read_build_info(_PLAYGROUND_WASM.read_bytes())

    assert info.main.path == "github.com/google/go-jsonnet"
    assert info.main.version is not None
    assert info.go_version.startswith("1.")
    assert info.deps
