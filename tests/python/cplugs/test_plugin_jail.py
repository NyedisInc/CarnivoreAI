
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from src.core.mcp import read_tools, tools
from src.core.mcp.caller import AgentCaller
from src.plugins.devwidgetlab.drafts import css_rules, files, preview, ship, store
from src.plugins.devwidgetlab.errors import DraftInvalid
from src.plugins.host import purge_guard
from src.plugins.runtime import fsguard, sandbox, watchdog
from src.plugins.runtime.dispatch import HostDispatcher, HostServices, PluginContext
from src.plugins.runtime.owner_tokens import OwnerTokens
from src.plugins.runtime.process import PluginProcess, PluginSpec, ProcessEnded
from src.plugins.runtime.supervisor import Supervisor
from tests.python.cplugs.taskmanager import test_task_manager_mcp as tm
from tests.python.cplugs.taskmanager.test_task_manager_mcp import manager  # noqa: F401

try:
    sandbox.find_interpreter()
    LIVE = sys.platform == "darwin" and os.path.exists("/usr/bin/sandbox-exec")
except sandbox.SandboxUnavailable:
    LIVE = False
live = pytest.mark.skipif(not LIVE, reason="needs macOS sandbox-exec and the framework Python")
KEY = "a" * 32
PRIVATE = "a private line of the owner"




def _layout(data: Path, code: Path) -> sandbox.Layout:
    interp, root = sandbox._python_runtime()
    runtime = code.parent / "runtime"
    runtime.mkdir(exist_ok=True)
    return sandbox.Layout(interpreter=interp, stdlib_root=root, runtime_dir=runtime, code_dir=code, data_dir=data)


def _jailed(layout: sandbox.Layout, script: str, *args: str) -> Dict[str, Any]:
    cmd = [str(layout.interpreter), "-I", "-B", "-c", script, str(layout.files_dir), *args]
    argv = sandbox.build_polyglot_command(layout, sandbox.write_profile(layout), cmd)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60, env=sandbox.allow_env(layout), cwd=layout.files_dir, check=False)
    assert done.stdout.strip(), done.stderr[-600:]
    return json.loads(done.stdout.strip().splitlines()[-1])


_SWAP_SCRIPT = r'''
import ctypes, json, os, shutil, sys, tempfile
files, victim = sys.argv[1], sys.argv[2]
parent, name = os.path.split(files)
libc = ctypes.CDLL(None, use_errno=True)
out = {}
def attempt(key, fn):
    try:
        fn(); out[key] = "ALLOWED"
    except Exception as exc:
        out[key] = type(exc).__name__
def swap_call(a, b):
    if libc.renamex_np(a.encode(), b.encode(), 2) != 0:
        raise OSError(ctypes.get_errno(), "renamex_np")
spellings = {"plain": files, "case": os.path.join(parent, name.upper()), "relative": "../" + name, "dots": files + "/../" + name,
             "firmlink": "/System/Volumes/Data" + files}
for label, path in spellings.items():
    attempt("rmdir_" + label, lambda: os.rmdir(path))
    attempt("rename_out_" + label, lambda: os.rename(path, os.path.join(parent, "moved")))
os.mkdir("sub")
attempt("rename_parent", lambda: os.rename(parent, parent + "-moved"))
attempt("exchange", lambda: swap_call(files + "/sub", files))
attempt("symlink_over", lambda: os.symlink(victim, files))
attempt("symlink_beside", lambda: os.symlink(victim, os.path.join(parent, "beside")))
os.symlink(victim, "link")
attempt("rename_link_over", lambda: os.rename("link", files))
attempt("hard_link_in", lambda: os.link(os.path.join(victim, "secret.txt"), "hard"))
attempt("read_through_link", lambda: open("link/secret.txt").read())
attempt("write_through_link", lambda: open("link/planted", "w").write("x"))
def ordinary():
    os.makedirs(files, exist_ok=True)
    os.makedirs("a/b", exist_ok=True)
    with open("a/b/f.tmp", "w") as fh:
        fh.write("1"); fh.flush(); os.fsync(fh.fileno())
    os.replace("a/b/f.tmp", "top.json")
    os.rename("a", "c")
    shutil.rmtree("c")
    with tempfile.NamedTemporaryFile(dir=files) as fh:
        fh.write(b"x")
    os.remove("top.json"); os.remove("link"); os.rmdir("sub")
    os.makedirs("src/x"); os.chmod(files, 0o700); os.utime(files)
    shutil.copytree("src", files, dirs_exist_ok=True)  # sets the mode and times of the folder itself
    os.rmdir("x"); shutil.rmtree("src")
    assert os.listdir(files) == [] , os.listdir(files)
attempt("ordinary", ordinary)
print(json.dumps(out))
'''


@live
def test_a_jailed_plugin_can_never_replace_its_own_folder_and_can_still_work_in_it(tmp_path):
    data, code, victim = tmp_path / "plugin-data" / KEY, tmp_path / "code", tmp_path / "victim"
    for folder in (data / "files", code, victim):
        folder.mkdir(parents=True)
    (victim / "secret.txt").write_text(PRIVATE)
    seen = _jailed(_layout(data, code), _SWAP_SCRIPT, str(victim))
    assert seen.pop("ordinary") == "ALLOWED"
    assert {k: v for k, v in seen.items() if v == "ALLOWED"} == {}
    assert len(seen) >= 17
    assert (data / "files").is_dir() and not (data / "files").is_symlink()
    assert sorted(p.name for p in data.iterdir()) == ["files"]
    assert [p.name for p in victim.iterdir()] == ["secret.txt"]


class Rig:

    def __init__(self, state: Path) -> None:
        self.alerts: List[Tuple[str, str, str]] = []
        self.dispatcher = HostDispatcher(HostServices(activity=lambda _r: None), OwnerTokens(b"t" * 32))
        self.sup = Supervisor(state, "9.9.9", self.dispatcher, lambda pid, key, why: self.alerts.append((pid, key, why)),
                              lambda _pid: {}, lambda _r: None, index={"expires_at": "2999-01-01T00:00:00Z"})
        self.data = state / "plugin-data" / KEY
        self.data.mkdir(parents=True)
        code = state / "plugins" / "clock"
        code.mkdir(parents=True)
        fixture = Path(__file__).parent / "runtime" / "fixtures" / "channel_plugin" / "main.py"
        (code / "main.py").write_text(fixture.read_text())
        ctx = PluginContext(plugin_id="clock", install_key=KEY, data_dir=self.data, granted=frozenset(), tier="local")
        self.spec = PluginSpec(ctx=ctx, code_dir=code, entry="main", capabilities=frozenset({"events", "tools"}), subscriptions=frozenset({"alert"}))


def _victim(tmp: Path) -> Path:
    folder = tmp / "victim"
    folder.mkdir()
    (folder / "secret.txt").write_text(PRIVATE)
    return folder


def _untouched(victim: Path) -> bool:
    return [p.name for p in victim.iterdir()] == ["secret.txt"] and (victim / "secret.txt").read_text() == PRIVATE


@pytest.mark.parametrize("swapped", ["files", "data"])
def test_a_plugin_whose_folder_became_a_link_is_stopped_with_its_own_alert(tmp_path, swapped):
    rig, victim = Rig(tmp_path / "state"), _victim(tmp_path)
    entry = rig.data / "files" if swapped == "files" else rig.data
    if swapped == "data":
        rig.data.rmdir()
    entry.symlink_to(victim)
    assert asyncio.run(rig.sup.enable(rig.spec)) == "integrity"
    assert rig.sup.process("clock") is None
    assert rig.alerts == [("clock", "files_replaced", "files_folder_replaced")]
    assert _untouched(victim) and entry.is_symlink()


@live
def test_the_same_plugin_runs_again_once_a_real_folder_is_back_and_under_a_linked_state_folder(tmp_path):
    real = tmp_path / "real-state"
    real.mkdir()
    (tmp_path / "state").symlink_to(real)
    rig, victim = Rig(tmp_path / "state"), _victim(tmp_path)
    (rig.data / "files").symlink_to(victim)

    async def go() -> Tuple[str, str]:
        first = await rig.sup.enable(rig.spec)
        (rig.data / "files").unlink()
        second = await rig.sup.enable(rig.spec)
        await rig.sup.shutdown()
        return first, second

    assert asyncio.run(asyncio.wait_for(go(), 60)) == ("integrity", "running")
    assert (rig.data / "files").is_dir() and _untouched(victim)


@pytest.mark.parametrize("mode", ["rpc", "oneshot"])
def test_both_start_paths_and_the_profile_writer_refuse_a_link_that_appeared_after_the_check(tmp_path, mode):
    data, code, victim = tmp_path / KEY, tmp_path / "code", _victim(tmp_path)
    data.mkdir()
    code.mkdir()
    (code / "main.py").write_text("")
    ctx = PluginContext(plugin_id="clock", install_key=KEY, data_dir=data, granted=frozenset())
    ends: List[str] = []

    async def ended(reason: str) -> None:
        ends.append(reason)

    layout = _layout(data, code)
    proc = PluginProcess(PluginSpec(ctx=ctx, code_dir=code, entry="main", run_mode=mode), layout, HostDispatcher(
        HostServices(activity=lambda _r: None), OwnerTokens(b"t" * 32)), "9.9.9", ended)

    async def go() -> None:
        if mode == "oneshot":
            await proc.start()
            (data / "files").rmdir()
        (data / "files").symlink_to(victim)
        with pytest.raises(ProcessEnded, match="integrity"):
            await (proc.request("route.handle", {}) if mode == "oneshot" else proc.start())

    asyncio.run(go())
    assert ends == ["integrity"] and _untouched(victim)
    with pytest.raises(sandbox.FilesFolderReplaced, match="remove the plugin"):
        sandbox.write_profile(layout)
    assert str(victim) not in sandbox.render_profile(layout)


@live
def test_a_link_put_there_between_the_check_and_the_start_opens_nothing(tmp_path):
    data, code, victim = tmp_path / KEY, tmp_path / "code", _victim(tmp_path)
    (data / "files").mkdir(parents=True)
    code.mkdir()
    layout = _layout(data, code)
    profile = sandbox.write_profile(layout)
    (data / "files").rmdir()
    (data / "files").symlink_to(victim)
    script = ("import json,sys\nout={}\n"
              "for k,p,m in (('read','/secret.txt','r'),('write','/planted','w')):\n"
              " try:\n  open(sys.argv[1]+p,m).close(); out[k]='ALLOWED'\n"
              " except OSError as e: out[k]=type(e).__name__\nprint(json.dumps(out))")
    cmd = [str(layout.interpreter), "-I", "-B", "-c", script, str(layout.files_dir)]
    done = subprocess.run(sandbox.build_polyglot_command(layout, profile, cmd), capture_output=True, text=True, timeout=60,
                          env=sandbox.allow_env(layout), cwd="/", check=False)
    assert json.loads(done.stdout) == {"read": "PermissionError", "write": "PermissionError"}
    assert _untouched(victim)


def test_the_disk_check_and_the_sizes_never_count_through_the_link(tmp_path):
    files, victim = tmp_path / "files", _victim(tmp_path)
    files.symlink_to(victim)
    verdict = watchdog.check_disk(files)
    assert (verdict.ok, verdict.code) == (False, "integrity")
    assert fsguard.tree_usage(files)[1] == 1
    assert watchdog.check_disk(victim).ok


def test_deleting_the_data_of_a_swapped_plugin_removes_the_link_only(tmp_path):
    victim, folder = _victim(tmp_path), tmp_path / "plugin-data" / KEY
    folder.mkdir(parents=True)
    (folder / "host.db").write_text("x")
    (folder / "files").symlink_to(victim)
    purge_guard.purge(folder, "clock", folder.parent, KEY)
    assert not folder.exists() and _untouched(victim)


def test_a_leftover_child_cannot_steer_a_purge_out_of_the_folder(tmp_path, monkeypatch):
    victim, folder = _victim(tmp_path), tmp_path / "plugin-data" / KEY
    (folder / "files" / "sub").mkdir(parents=True)
    (folder / "files" / "sub" / "secret.txt").write_text("the plugin's own")
    real_plan = purge_guard.plan

    def plan_then_swap(*args: Any) -> purge_guard.PurgePlan:
        planned = real_plan(*args)
        (folder / "files" / "sub").rename(folder / "files" / "old")
        (folder / "files" / "sub").symlink_to(victim)
        return planned

    monkeypatch.setattr(purge_guard, "plan", plan_then_swap)
    with pytest.raises(OSError):
        purge_guard.purge(folder, "clock", folder.parent, KEY)
    assert _untouched(victim)



WEB = Path(__file__).resolve().parents[3] / "web"
CELL = "files/web/src/widget-harness/Cell.svelte"
buildable = pytest.mark.skipif(not (LIVE and shutil.which("node") and (WEB / "node_modules" / ".bin" / "vite").exists()),
                               reason="needs macOS sandbox-exec, node and web/node_modules")
_BUILD_SCRIPT = """
const fs = require('fs'), cp = require('child_process'), draft = process.env.LAB_DRAFT_DIR;
const say = (key, fn) => { let r; try { fn(); r = 'ALLOWED'; } catch (e) { r = 'refused'; } console.error(`JAIL ${key} ${r}`); };
console.error('JAIL ran yes');
say('write_draft', () => fs.writeFileSync(draft + '/captures/planted', 'x'));
say('write_record', () => fs.writeFileSync(draft + '/build/build.json', 'x'));
say('write_checkout', () => fs.writeFileSync(CHECKOUT + '/web/src/planted', 'x'));
say('read_outside', () => fs.readFileSync(CHECKOUT + '/config.json'));
say('start_program', () => cp.execFileSync('/bin/echo', ['x']));
say('swap_output', () => fs.renameSync(draft + '/build/site', draft + '/build/moved'));
console.error('JAIL env ' + Object.keys(process.env).sort().join(','));
module.exports = function () {};
"""


@pytest.fixture
def lab(tmp_path: Path, monkeypatch):  # noqa: ANN201
    repo, storage = tmp_path / "checkout", tmp_path / "state" / "cplugs" / "devwidgetlab"
    page = repo / "web" / "src" / "widget-harness"
    page.mkdir(parents=True)
    for config in WEB.glob("vite.*.ts"):
        shutil.copy2(config, repo / "web")
    (repo / "web" / "package.json").write_text('{"type": "module"}')
    (repo / "web" / "node_modules").symlink_to(WEB / "node_modules")
    (repo / "config.json").write_text(PRIVATE)
    (page / "index.html").write_text('<html><head><link rel="stylesheet" href="/static/css/popup-focus.css"></head><body>'
                                     '<script type="module" src="./main.ts"></script></body></html>')
    (page / "main.ts").write_text("import './app.css';\nimport { mount } from 'svelte';\nimport Cell from './Cell.svelte';\nmount(Cell, { target: document.body });\n")
    (page / "app.css").write_text('@layer theme, utilities;\n@import "tailwindcss/theme.css" layer(theme) prefix(tw);\n'
                                  '@import "tailwindcss/utilities.css" layer(utilities) source(none) prefix(tw);\n@source "./";\n')
    (page / "Cell.svelte").write_text("<p>shipped</p>")
    (page / "Other.svelte").write_text('<p class="tw:mt-[37px]">tailwind makes the classes the checkout uses</p>')
    folder = storage / "drafts" / "pulse-board"
    (folder / "captures").mkdir(parents=True)
    (folder / "draft.json").write_text(json.dumps({"slug": "pulse-board", "kind": "revision", "widget": "core.pulse-board", "state": "starter"}))
    monkeypatch.setattr(preview, "require_buildable", lambda _storage: repo)
    monkeypatch.setattr(store, "root_of", lambda _folder: repo)
    return storage, folder, repo


def _build(storage: Path) -> Dict[str, Any]:
    async def run() -> None:
        preview.start_build(storage, "pulse-board")
        await preview._job["task"]
    asyncio.run(run())
    return store.read_build(storage / "drafts" / "pulse-board")


@pytest.mark.parametrize("rule", ['@plugin "./x.js";', "@config './x.js';", '@PlugIn"./x.js";', '@\\70 lugin "./x.js";', '@\\000063onfig "./x.js";', '@pl/**/ugin "./x.js";',
                                  'a{content:"/*"} @plugin "./x.js"; b{content:"*/"}', 'a{content:"/*"} @plu/**/gin "./x.js"; b{content:"*/"}',
                                  'a{content:"/*"} @\\63 on/*\\*/x*/fig "./x.js"; b{content:"*/"}', '@/**/plugin "./x.js";', '@p/**/lug/* x *//**/\\69 n "./x.js";',
                                  '<p style="&#64;plugin \'./x.js\'; background: url(a)">', '<p style="&commat;con&#x66;ig \'./x.js\'; background: url(a)">'])
def test_a_style_rule_that_loads_a_script_is_refused_when_written_and_again_before_the_build(lab, rule: str) -> None:
    storage, folder, _repo = lab
    for rel, text in ((CELL, f"<p>x</p>\n<style>\n{rule}\n</style>"), ("files/web/src/widget-harness/more.css", rule), ("captures/notes.txt", rule)):
        with pytest.raises(DraftInvalid, match="cannot load a script"):
            files.write_file(folder, rel, text)
        assert not (folder / rel).exists()
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text)
        with pytest.raises(DraftInvalid, match="cannot load a script"):
            preview.start_build(storage, "pulse-board")
        (folder / rel).unlink()


@pytest.mark.parametrize("text", ["mail me@config.example about it", "import x from '@pluginhouse/core';", "<style>.plugin { color: red } @media print { a { color: red } }</style>",
                                  "import '../../lib/a.css'; // \\ and /* marks */", "/** @param a - x */ @media/* wide */(width > 9px) { a { color: red } }",
                                  '<p title="a &amp; b">&lt;config&gt;</p>', "const cells = import.meta.glob('@/**/*.svelte');", "@pl/* a note */ugins { color: red }"])
def test_ordinary_draft_text_is_still_written(lab, text: str) -> None:
    assert files.write_file(lab[1], CELL, text)["created"]


@pytest.mark.parametrize("name", ["index.html", "Face.HTML"])
@pytest.mark.parametrize("body", ["<style>@plu<![CDATA[gin './x.js';]]></style>", "<STYLE media=all>@con</x>fig './x.js';</STYLE>", "<style><![CDATA[@plu]]>gin './x.js';</style>"])
def test_a_page_with_a_style_element_is_refused_and_the_same_page_without_it_ships(lab, name: str, body: str) -> None:
    storage, folder, repo = lab
    rel = f"files/web/src/widget-harness/{name}"
    page = folder / rel
    with pytest.raises(DraftInvalid, match="has a style element: a draft's styles cannot load a script"):
        files.write_file(folder, rel, f"<body><svg>{body}</svg></body>")
    page.parent.mkdir(parents=True)
    page.write_text(f"<body><svg>{body}</svg></body>")
    with pytest.raises(DraftInvalid, match="has a style element"):
        preview.prepare_build(storage, "pulse-board")
    assert [p for p in ship.plan(folder, repo)["problems"] if "has a style element" in p]
    files.write_file(folder, rel, '<body><p style="color: red">plain</p></body>')
    assert not ship.plan(folder, repo)["problems"]


def test_a_picture_that_happens_to_hold_the_marks_does_not_stop_a_draft(lab) -> None:
    storage, folder, repo = lab
    files.write_file(folder, CELL, "<p>drafted</p>")
    (folder / "captures" / "look.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff@/*\x00\x9c@p/*\xfe*/\x01@CON/*" + bytes(range(256)))
    assert preview.prepare_build(storage, "pulse-board")[0] == folder
    assert not ship.plan(folder, repo)["problems"]


def test_the_rule_check_stays_quick_on_a_hostile_file() -> None:
    began = time.process_time()
    for piece in ("@/ *", "/**/", "@plu", "&#64;", "\\40 "):
        css_rules.check_text("a.css", "@x" + piece * (files.MAX_BYTES // len(piece)))
    css_rules.check_text("a.css", "@" + "/**/" * (files.MAX_BYTES // 4) + "x")
    css_rules.check_text("a.css", "@/*" * 20 + "z*" * (files.MAX_BYTES // 2 - 40))
    with pytest.raises(DraftInvalid, match="more than 20 comments right behind an @ sign"):
        css_rules.check_text("a.css", "@/*" * (files.MAX_BYTES // 3))
    with pytest.raises(DraftInvalid, match="a.css has a character code that is far too long"):
        css_rules.check_text("a.css", "&#" + "1" * 5000)
    assert time.process_time() - began < 30


@pytest.mark.parametrize("name", ["package.json", ".env", ".env.production", ".postcssrc.json", "PostCSS.config.cjs", "svelte.config.js"])
def test_a_draft_cannot_ship_a_file_the_build_tool_runs_by_its_name(lab, name: str) -> None:
    _storage, folder, repo = lab
    files.write_file(folder, CELL, "<p>drafted</p>")
    planted = folder / "files" / "web" / "src" / "widget-harness" / name
    planted.write_text("{}")
    problems = ship.plan(folder, repo)["problems"]
    assert [p for p in problems if name in p and "cannot ship it" in p], problems
    with pytest.raises(DraftInvalid, match="cannot ship it"):
        ship.apply(folder, repo, folder.parent / "trash")
    planted.unlink()
    assert not [p for p in ship.plan(folder, repo)["problems"] if "cannot ship it" in p]


@buildable
def test_a_draft_builds_with_its_tailwind_classes_in_the_sandbox(lab) -> None:
    storage, folder, _repo = lab
    files.write_file(folder, CELL, '<p class="tw:mt-[37px] mine">drafted</p>\n<style>\n.mine { color: rebeccapurple }\n</style>')
    for _ in range(2):
        built = _build(storage)
        assert built["state"] == "built", (folder / "build" / "build.log").read_text()[-900:]
    css, page = (folder / "build" / "site" / "draft.css").read_text(), (folder / "build" / "site" / "draft.js").read_text()
    assert "37px" in css and ("rebeccapurple" in css or "#639" in css) and "drafted" in page


@buildable
def test_a_script_that_still_got_into_the_build_reaches_nothing(lab, monkeypatch) -> None:
    storage, folder, repo = lab
    monkeypatch.setenv("LAB_TEST_TOKEN", PRIVATE)
    (folder / "captures" / "p.cjs").write_text(_BUILD_SCRIPT.replace("CHECKOUT", json.dumps(str(repo))))
    (folder / CELL).parent.mkdir(parents=True)
    (folder / CELL).write_text(f'<p>x</p>\n<style>\n@plugin "{folder}/captures/p.cjs";\np {{ color: red }}\n</style>')
    monkeypatch.setattr("src.plugins.devwidgetlab.drafts.css_rules.check_folder", lambda _folder: None)
    _build(storage)
    said = dict(line.split(" ", 2)[1:] for line in (folder / "build" / "build.log").read_text().splitlines() if line.startswith("JAIL "))
    env = set(said.pop("env").split(","))
    assert said.pop("ran") == "yes" and set(said.values()) == {"refused"}, said
    assert "LAB_TEST_TOKEN" not in env and {"PATH", "HOME", "LANG", "LAB_DRAFT_DIR"} <= env
    assert not (folder / "captures" / "planted").exists() and not (repo / "web" / "src" / "planted").exists()


def test_without_a_sandbox_the_draft_is_not_built_and_says_why(lab, monkeypatch) -> None:
    def missing() -> None:
        raise sandbox.SandboxUnavailable(sandbox.NO_LINUX_SANDBOX)
    monkeypatch.setattr(sandbox, "_find_node", lambda: Path(sys.executable))
    monkeypatch.setattr(sandbox, "require_backend", missing)
    built = _build(lab[0])
    assert built["state"] == "failed" and "install bubblewrap" in built["error"]



READER = AgentCaller("mcp-token:7", "mcp-token:7", "mcp-token:7", token_name="reader", scope="read")
PLANTED = "ghp_" + "Ab1" * 12
COMMAND = f"curl -H 'Authorization: Bearer {PLANTED}' https://example.com"


def _ask(app: Any, caller: AgentCaller, name: str, args: Dict[str, Any]) -> str:
    result = asyncio.run(tools.call_tool(app, caller, name, args))
    return "\n".join(block["text"] for block in result["content"])


def test_every_read_tool_stars_a_credential_for_a_read_only_token(monkeypatch) -> None:
    async def planted(_manager: Any, _caller: AgentCaller, _args: Dict[str, Any]) -> Dict[str, Any]:
        return {"content": [{"type": "text", "text": json.dumps({"rows": [{"text": COMMAND, "tokens": 5}]})}, {"type": "text", "text": COMMAND}]}
    for switches in (tools.tool_switches, tools.agent_tool_switches, tools.notify_tools, tools.attachment_probe_tool):
        monkeypatch.setattr(switches, "hidden_reason", lambda *_a, **_k: "")
    monkeypatch.setattr(tools.cplug_mcp, "available", lambda *_a, **_k: True)
    reads = [name for name in tools._TOOLS if name not in tools.WRITE_TOOLS]
    for name in reads:
        monkeypatch.setitem(tools._TOOLS, name, (*tools._TOOLS[name][:3], planted))
    answers = {name: _ask(None, READER, name, {}) for name in reads}
    assert len(reads) > 150 and {"runs_list", "run_get", "task_manager_tasks_list", "task_manager_changes", "task_manager_entries_list"} <= set(reads)
    assert [n for n in reads if "example.com" not in answers[n]] == []
    assert {n for n in reads if PLANTED in answers[n]} == set(read_tools.UNSTARRED_READS) == set()
    assert all('"tokens": 5' in text for text in answers.values())


def test_the_run_log_stars_a_command_for_every_caller(manager, monkeypatch) -> None:
    async def runs(_request: Any, *_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        return {"run_id": "run_ab12cd34ef56", "command": COMMAND, "exit_code": 0}
    monkeypatch.setattr("src.api.run_routes.list_runs", runs)
    monkeypatch.setattr("src.api.run_routes.get_run", runs)
    for caller in (READER, tm.CALLER):
        for name, args in (("runs_list", {}), ("run_get", {"run_id": "run_ab12cd34ef56"})):
            text = _ask(manager, caller, name, args)
            assert PLANTED not in text and "https://example.com" in text and "run_ab12cd34ef56" in text, (name, text)


def test_an_agent_reads_its_own_task_in_full_and_a_token_reads_it_starred(manager) -> None:
    store_ = tm.huddle_store(manager)
    item = store_.add("12", COMMAND, actor="joe")["id"]
    store_.post(item, f"use this one: {COMMAND}", actor="joe")
    for name, args in (("task_manager_tasks_list", {"list": "12", "fields": "full"}), ("task_manager_changes", {"list": "12", "since": 0})):
        whole, starred = (_ask(manager, caller, name, args) for caller in (tm.CALLER, READER))
        assert PLANTED in whole, (name, whole)
        assert PLANTED not in starred and "use this one" in starred and "https://example.com" in starred, (name, starred)
