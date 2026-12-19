#!/usr/bin/env python3
import base64, hashlib, hmac, json, os, struct, subprocess, sys, time, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTSRV = REPO / "scripts" / "testsrv"
HOLD_SECONDS = 4 * 3600


def run(*args: str) -> str:
    done = subprocess.run(args, cwd=REPO, capture_output=True, text=True, timeout=300, check=True)
    return done.stdout


def totp(secret: str) -> str:
    key = base64.b32decode(secret.strip().upper() + "=" * (-len(secret.strip()) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def main() -> int:
    holder = subprocess.Popen(["sleep", str(HOLD_SECONDS)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    env = dict(os.environ, LC_ALL="en_US.UTF-8")
    out = subprocess.run([str(TESTSRV), "lease", "--pid", str(holder.pid)], cwd=REPO, capture_output=True, text=True, env=env, timeout=300).stdout
    slot = next(line.split("=")[1] for line in out.splitlines() if line.startswith("export TESTSRV_SLOT="))
    base = next(line.split("=", 1)[1] for line in out.splitlines() if line.startswith("export TESTSRV_BASE="))
    slot_dir = Path.home() / "dev-worktrees" / ".testsrv" / f"slot{slot}"
    cfg_path = slot_dir / "config.json"
    cfg = json.loads(cfg_path.read_text())
    stand_in = f'python3 {REPO}/scripts/chat_e2e/fake_claude.py "$@"'
    for profile in cfg["launch_profiles"]["profiles"]:
        if profile["id"] == "claude":
            profile["custom_command"] = {"script": stand_in, "entry": None}
    for wrapper in cfg["agents"]["wrappers"]:
        if wrapper["id"] == "claude":
            wrapper["script"] = stand_in
    cfg_path.write_text(json.dumps(cfg, indent=2))
    run(str(TESTSRV), "point", "--slot", slot, str(REPO))
    state = json.loads((slot_dir / "auth-state.json").read_text())
    token = next(i["value"] for i in state["origins"][0]["localStorage"] if i["name"] == "claude_tunnel_token")

    def api(method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(f"{base}/api/v1{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read()
            return json.loads(text) if text else {}

    revision = api("GET", "/cplugs/sessionchat")["revision"]
    api("PUT", "/cplugs/sessionchat", {"enabled": True, "revision": revision})
    for name in ("phone-a", "phone-b"):
        folder = slot_dir / "work" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".fake-claude.json").write_text(json.dumps({"seed": 0, "delay": 1.5}))
        api("POST", "/sessions", {"project_name": name, "working_dir": str(folder), "agent_type": "claude", "auto_start_claude": True, "copy_templates": False})
    secret = next(l.split("=", 1)[1] for l in (slot_dir / ".env").read_text().splitlines() if l.startswith("TOTP_SECRET="))
    print(f"url: {base}/session/phone-a   (open it on the phone, or a window under 1024 px wide)")
    print(f"sign-in code now: {totp(secret)}   (changes every 30 s)")
    print(f"slot {slot}; stop with: scripts/testsrv down --slot {slot}; kill {holder.pid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
