
from __future__ import annotations

import importlib.util
import json
import re
import stat
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PAYLOAD = ROOT / "macOS" / "payload"
BUILD = PAYLOAD / "build-payload.sh"
LINUX_TRIPLE = "x86_64-unknown-linux-gnu"
PBS_SHA = "ffa8f85f1b56e88b687f08d743d817015524b86a9365fd921243132b80f1a36d"
TMUX_SHA = "cc56bd1cc873eb6089c615f0496b072385bda8a6d944069f38564a5d49c128aa"

SPEC = importlib.util.spec_from_file_location("gen_notices", PAYLOAD / "gen_notices.py")
gn = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("gen_notices", gn)
SPEC.loader.exec_module(gn)

ELF = b"\x7fELF" + b"\0" * 12


def pins(target: str) -> dict:
    out = subprocess.run(["bash", str(BUILD), "--pins", target], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


@pytest.mark.parametrize("alias", [LINUX_TRIPLE, "linux-x86_64", "linux-x64"])
def test_linux_pins_carry_the_measured_shas(alias: str) -> None:
    got = {c["name"]: c for c in pins(alias)["components"]}
    assert got["python"]["sha256"] == PBS_SHA and "x86_64-unknown-linux-gnu-install_only_stripped" in got["python"]["url"]
    assert got["tmux"]["sha256"] == TMUX_SHA and got["tmux"]["url"].endswith("/v3.7c/tmux-3.7c-linux-x86_64.tar.gz")
    assert got["tmux"]["version"] == "3.7c" and got["python"]["version"] == "3.12.15"


def test_macos_x86_64_stays_macos_and_an_unknown_target_is_refused() -> None:
    assert "apple-darwin" in pins("x86_64")["components"][0]["url"]
    assert subprocess.run(["bash", str(BUILD), "--pins", "linux-arm64"], capture_output=True).returncode != 0


def strip_function() -> str:
    text = BUILD.read_text()
    m = re.search(r"^strip_linux_libs\(\) \{\n.*?^\}\n", text, re.S | re.M)
    assert m, "strip_linux_libs() not found in build-payload.sh"
    return m.group(0)


def run_strip(tmp_path: Path, needed_by_other: bool, with_readelf: bool = True) -> tuple[int, Path, str]:
    tree = tmp_path / "payload-x86_64"
    lib = tree / "python" / "lib"
    (lib / "python3.12" / "lib-dynload").mkdir(parents=True)
    for n in ("libpython3.12.so", "libpython3.12.so.1.0", "libpython3.so", "libtcl9.0.so", "libtcl9tk9.0.so"):
        (lib / n).write_bytes(ELF)
    (lib / "python3.12" / "lib-dynload" / "_ssl.so").write_bytes(ELF)
    stub = tmp_path / "bin"
    stub.mkdir()
    if with_readelf:
        r = stub / "readelf"
        r.write_text('#!/bin/sh\ncase "$2" in\n  *_ssl.so) [ "%s" = 1 ] && echo " 0x1 (NEEDED) Shared library: [libpython3.12.so.1.0]" ;;\n'
                     '  *libtcl9tk9.0.so) echo " 0x1 (NEEDED) Shared library: [libtcl9.0.so]" ;;\nesac\nexit 0\n' % int(needed_by_other))
        r.chmod(r.stat().st_mode | stat.S_IEXEC)
    script = tmp_path / "t.sh"
    script.write_text("set -euo pipefail\n" + strip_function() + f'strip_linux_libs "{tree}"\n')
    if not with_readelf:
        for tool in ("find", "grep", "rm"):
            (stub / tool).symlink_to(shutil.which(tool))
    env = {"PATH": f"{stub}:/usr/bin:/bin" if with_readelf else str(stub), "HOME": str(tmp_path)}
    bash = "/bin/bash" if Path("/bin/bash").exists() else "/usr/bin/bash"
    run = subprocess.run([bash, str(script)], env=env, capture_output=True, text=True)
    return run.returncode, lib, run.stderr


def test_strip_removes_libpython_when_nothing_needs_it(tmp_path: Path) -> None:
    rc, lib, _ = run_strip(tmp_path, needed_by_other=False)
    assert rc == 0
    assert not any(p.name.startswith(("libpython", "libtcl9")) for p in lib.iterdir())


def test_strip_refuses_while_another_elf_needs_libpython(tmp_path: Path) -> None:
    rc, lib, _ = run_strip(tmp_path, needed_by_other=True)
    assert rc != 0 and (lib / "libpython3.12.so.1.0").exists(), "the gate must keep the library when a file needs it"


def test_strip_fails_closed_without_readelf(tmp_path: Path) -> None:
    rc, lib, err = run_strip(tmp_path, needed_by_other=False, with_readelf=False)
    assert rc != 0 and (lib / "libpython3.12.so").exists()
    assert "readelf (binutils) is required" in err


def elf_tree(root: Path) -> Path:
    tree = root / "payload-x86_64"
    sp = gn.site_packages(tree)
    (tree / "bin").mkdir(parents=True)
    (tree / "PAYLOAD.json").write_text('{"arch":"x86_64","os":"linux"}')
    (tree / "bin" / "tmux").write_bytes(ELF)
    (sp / "foo").mkdir(parents=True)
    (sp / "foo" / "_x.so").write_bytes(ELF)
    dist = sp / "foo-1.0.dist-info"
    (dist / "licenses").mkdir(parents=True)
    (dist / "METADATA").write_text("Metadata-Version: 2.4\nName: foo\nVersion: 1.0\nLicense-Expression: MIT\nLicense-File: LICENSE\n\nbody\n")
    (dist / "RECORD").write_text("foo/_x.so,sha256=x,1\n")
    (dist / "licenses" / "LICENSE").write_text("MIT License. Permission is hereby granted, free of charge.")
    return tree


def test_elf_files_are_covered_and_musl_is_listed_only_for_linux(tmp_path: Path) -> None:
    recipe = json.loads(gn.RECIPE.read_text())
    pins_ = {"python": {"version": "3.12.15", "build": "20261009"}, "tmux": {"version": "3.7c"}}
    recipe["components"] = [c for c in recipe["components"] if c["id"] in ("tmux", "musl")]
    recipe["binary_rules"] = [{"glob": "bin/tmux", "component": "tmux"}]
    tree = elf_tree(tmp_path)
    entries = gn.build_notices(trees=[tree], recipe=recipe, lock_text="foo==1.0 \\\n", pins=pins_)
    assert {"tmux", "musl libc", "foo"} <= {e.name for e in entries}
    (tree / "python" / "lib").mkdir(parents=True, exist_ok=True)
    (tree / "python" / "lib" / "libstray.so").write_bytes(ELF)
    with pytest.raises(gn.NoticeError, match="libstray.so: no notice covers"):
        gn.build_notices(trees=[tree], recipe=recipe, lock_text="foo==1.0 \\\n", pins=pins_)


def test_lock_markers_follow_the_tree_os() -> None:
    lock = "a==1 ; sys_platform == 'linux' \\\nb==2 ; sys_platform == 'darwin' \\\nc==3 ; sys_platform == 'win32' \\\n"
    assert gn.parse_lock(lock, None, "linux") == [("a", "1")]
    assert gn.parse_lock(lock) == [("b", "2")]


def test_only_intel_macos_needs_the_old_cryptography_wheel() -> None:
    lock = (PAYLOAD / "runtime.lock").read_text()
    for machine, system, expected in (("x86_64", "linux", "50.0.0"),
                                      ("arm64", "darwin", "50.0.0"),
                                      ("x86_64", "darwin", "48.0.1")):
        pins = gn.parse_lock(lock, machine, system)
        assert [version for name, version in pins if name == "cryptography"] == [expected]
