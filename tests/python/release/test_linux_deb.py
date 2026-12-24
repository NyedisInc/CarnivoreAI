
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
MAC = REPO / "macOS"
SCRIPT = MAC / "scripts" / "release-build-linux.sh"
PKG = json.loads((MAC / "package.json").read_text())
DEB_ENV = os.environ.get("CARNIVORE_DEB", "")


def _run(cmd: list[str], env: dict[str, str] | None = None, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120, **kw)


def test_deb_config_contract() -> None:
    deb = PKG["build"]["deb"]
    depends = " ".join(deb["depends"])
    for needed in ("libsecret-tools", "lsof", "rsync", "bubblewrap", "libsecret-1-0", "libnss3"):
        assert needed in depends
    for bundled_or_dropped in ("python3", "sqlite3", "tmux", "zsh"):
        assert bundled_or_dropped not in depends
    assert "afterInstall" not in deb and "afterRemove" not in deb, "custom scripts would drop /usr/bin/carnivore and the AppArmor profile (DAR 4)"
    assert deb["packageName"] == "carnivore"
    assert deb["artifactName"] == "carnivore_${version}_amd64.deb"
    assert PKG["build"]["linux"]["target"] == [{"target": "deb", "arch": ["x64"]}]


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
def test_release_build_fails_closed_before_building(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    before = sorted(p.name for p in (MAC / "dist-linux").glob("*")) if (MAC / "dist-linux").exists() else None
    env = {**os.environ, "HOME": str(home)}
    env.pop("CARNIVORE_RELEASE_KEY", None)
    env.pop("CARNIVORE_RELEASE_PUB", None)

    missing = _run(["bash", str(SCRIPT), "--prepare"], env=env)
    assert missing.returncode != 0
    assert str(home / ".minisign" / "carnivore-release.pub") in missing.stderr
    assert "Nothing was built" in missing.stderr

    (home / ".minisign").mkdir()
    (home / ".minisign" / "carnivore-release.pub").write_text("untrusted comment: x\nRWQ_not_pinned_anywhere_in_release_keys\n")
    unpinned = _run(["bash", str(SCRIPT), "--prepare"], env=env)
    assert unpinned.returncode != 0
    assert "not pinned in macOS/release-keys.js" in unpinned.stderr
    assert "Nothing was built" in unpinned.stderr

    (home / ".minisign" / "carnivore-release.pub").write_text("untrusted comment: only one line\n")
    oneline = _run(["bash", str(SCRIPT), "--prepare"], env=env)
    assert oneline.returncode != 0 and "no key on line 2" in oneline.stderr

    skip = _run(["bash", str(SCRIPT), "--prepare"], env={**env, "CARNIVORE_SKIP_PAYLOAD": "1"})
    assert skip.returncode != 0 and "Nothing was built" in skip.stderr
    after = sorted(p.name for p in (MAC / "dist-linux").glob("*")) if (MAC / "dist-linux").exists() else None
    assert after == before, "a refused release must not touch the build output"
    assert not any((home / ".minisign").glob("*.minisig"))


def _verifier_script() -> str:
    return (
        "const fs=require('node:fs');const f=require(process.argv[1]);"
        "const r=f.verifyMinisign({message:fs.readFileSync(process.argv[2]),signatureText:fs.readFileSync(process.argv[3],'utf8'),publicKeys:[process.argv[4]]});"
        "console.log(JSON.stringify(r));process.exit(r.ok?0:3)"
    )


def _node_env() -> dict[str, str]:
    return {**os.environ, "NODE_PATH": os.environ.get("CARNIVORE_NODE_PATH", str(MAC / "node_modules"))}


@pytest.mark.skipif(shutil.which("minisign") is None, reason="minisign is not installed: the cross-implementation check cannot run")
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_app_verifier_accepts_real_minisign_and_refuses_tamper(tmp_path: Path) -> None:
    probe = _run(["node", "-e", "require('semver')"], env=_node_env())
    if probe.returncode != 0:
        pytest.skip("semver is not resolvable for node (run npm ci in macOS/ or set CARNIVORE_NODE_PATH)")
    key, pub, msg = tmp_path / "k.key", tmp_path / "k.pub", tmp_path / "latest-linux.json"
    assert _run(["minisign", "-G", "-W", "-s", str(key), "-p", str(pub)]).returncode == 0
    msg.write_text(json.dumps({"version": "9.9.9"}))
    publine = pub.read_text().splitlines()[1]
    feed = str(MAC / "linux-update-feed.js")

    assert _run(["minisign", "-S", "-l", "-s", str(key), "-m", str(msg), "-x", str(tmp_path / "legacy.minisig")]).returncode == 0
    ok = _run(["node", "-e", _verifier_script(), feed, str(msg), str(tmp_path / "legacy.minisig"), publine], env=_node_env())
    assert ok.returncode == 0, ok.stdout + ok.stderr

    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps({"version": "9.9.8"}))
    bad = _run(["node", "-e", _verifier_script(), feed, str(tampered), str(tmp_path / "legacy.minisig"), publine], env=_node_env())
    assert bad.returncode == 3 and "does not verify" in bad.stdout

    assert _run(["minisign", "-S", "-s", str(key), "-m", str(msg), "-x", str(tmp_path / "prehashed.minisig")]).returncode == 0
    prehashed = _run(["node", "-e", _verifier_script(), feed, str(msg), str(tmp_path / "prehashed.minisig"), publine], env=_node_env())
    assert prehashed.returncode == 3 and "legacy Ed" in prehashed.stdout


needs_deb = pytest.mark.skipif(
    not (DEB_ENV and Path(DEB_ENV).is_file() and shutil.which("dpkg-deb")),
    reason="CARNIVORE_DEB does not name a built .deb, or dpkg-deb is missing (build one with macOS/scripts/release-build-linux.sh --unsigned-proof)",
)


@needs_deb
def test_built_deb_contents(tmp_path: Path) -> None:
    deb = DEB_ENV
    info = _run(["dpkg-deb", "-I", deb]).stdout
    assert "Package: carnivore" in info and "Architecture: amd64" in info
    depends = next(line for line in info.splitlines() if line.strip().startswith("Depends:"))
    assert "libsecret-tools" in depends and "lsof" in depends and "rsync" in depends
    for absent in ("zsh", "python3", "tmux", "sqlite3"):
        assert absent not in depends

    names = _run(["dpkg-deb", "-c", deb]).stdout
    for path in (
        "/opt/Carnivore/carnivore", "/opt/Carnivore/chrome-sandbox", "/opt/Carnivore/resources/apparmor-profile",
        "/opt/Carnivore/resources/payload/payload-x86_64/bin/tmux", "/opt/Carnivore/resources/THIRD-PARTY-NOTICES.txt",
        "/opt/Carnivore/resources/LICENSES.chromium.html", "/usr/share/applications/carnivore.desktop",
    ):
        assert f" .{path}\n" in names + "\n", path

    ctl, out = tmp_path / "ctl", tmp_path / "out"
    assert _run(["dpkg-deb", "-e", deb, str(ctl)]).returncode == 0
    postinst = (ctl / "postinst").read_text()
    assert "update-alternatives" in postinst and "apparmor" in postinst and "chrome-sandbox" in postinst
    assert "update-alternatives" in (ctl / "postrm").read_text()

    subprocess.run(["dpkg-deb", "-x", deb, str(out)], check=True, timeout=300)
    desktop = (out / "usr/share/applications/carnivore.desktop").read_text()
    assert "Exec=/opt/Carnivore/carnivore %U" in desktop
    assert "x-scheme-handler/carnivore" in desktop


@pytest.mark.skipif(shutil.which("minisign") is None or shutil.which("node") is None, reason="minisign or node is not installed")
def test_sign_refuses_a_manifest_that_does_not_match_the_deb(tmp_path: Path) -> None:
    import hashlib

    pinned = _run(["node", "-p", 'require("./release-keys").RELEASE_PUBLIC_KEYS[0]'], cwd=MAC).stdout.strip()
    assert pinned, "no key pinned in release-keys.js"
    pub = tmp_path / "pinned.pub"
    pub.write_text(f"untrusted comment: pinned\n{pinned}\n")
    key, own_pub = tmp_path / "t.key", tmp_path / "t.pub"
    assert _run(["minisign", "-G", "-W", "-s", str(key), "-p", str(own_pub)]).returncode == 0
    rel = tmp_path / "rel"
    rel.mkdir()
    body = b"not really a deb\n"
    deb = rel / "carnivore_9.9.9_amd64.deb"
    deb.write_bytes(body)
    sha = hashlib.sha512(body).hexdigest()
    (rel / (deb.name + ".sha512")).write_text(f"{sha}  {deb.name}\n")
    manifest = rel / "latest-linux.json"

    def write_manifest(sha512: str) -> None:
        manifest.write_text(json.dumps({"version": "9.9.9", "file": deb.name, "size": len(body), "sha512": sha512}) + "\n")

    env = {**os.environ, "CARNIVORE_RELEASE_KEY": str(key), "CARNIVORE_RELEASE_PUB": str(pub)}
    write_manifest("0" * 128)
    bad = _run(["bash", str(SCRIPT), "--sign", str(rel)], env=env)
    assert bad.returncode != 0 and "sha512 does not match" in bad.stderr and "Nothing was signed" in bad.stderr
    assert not list(rel.glob("*.minisig")), "a refused manifest must leave no signature"

    write_manifest(sha)
    ok = _run(["bash", str(SCRIPT), "--sign", str(rel)], env=env)
    assert (rel / (deb.name + ".minisig")).exists() and (rel / "latest-linux.json.minisig").exists()
    assert ok.returncode != 0 and "does not verify against" in ok.stderr
