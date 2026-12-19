
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

import pytest

from scripts.maintenance import offload_e2e_report
from src.plugins.save.offload.e2e import model as M, runner
from tests.python.cplugs.save.offload.test_e2e_report import ID, TextIndex, _run, _status, offloaded  # noqa: F401
from tests.python.cplugs.save.vault_helpers import World


def _empty_ledger(world: World) -> None:
    path = world.vault.root / "vault-offload.json"
    data = json.loads(path.read_text())
    data["conversations"] = {}
    path.write_text(json.dumps(data))


def test_a_report_over_no_conversation_is_unknown_never_pass(offloaded: World, tmp_path: Path) -> None:
    _empty_ledger(offloaded)
    report = _run(offloaded, tmp_path, TextIndex())
    assert report["conversations"] == 0 and report["overall"] == M.UNKNOWN and runner.exit_code(report) == 3
    assert M.overall([M.line(M.INSTALL, M.CHECK_DATABASE, M.PASS)]) == M.UNKNOWN


def test_sample_zero_makes_the_restore_check_unknown(offloaded: World, tmp_path: Path) -> None:
    report = _run(offloaded, tmp_path, TextIndex(), sample=0)
    assert report["totals"][M.CHECK_RESTORE][M.UNKNOWN] == 1 and report["overall"] == M.UNKNOWN and runner.exit_code(report) == 3


def _parts(world: World, tmp_path: Path, mod: int = 2) -> List[Dict]:
    return [_run(world, tmp_path, TextIndex(), slice=(mod, rem), reuse_copies=rem > 0) for rem in range(mod)]


def test_a_merge_with_a_missing_part_is_unknown_never_pass(offloaded: World, tmp_path: Path) -> None:
    parts = _parts(offloaded, tmp_path)
    merged = runner.merge_reports(parts[:1])
    assert merged["overall"] == M.UNKNOWN and merged["totals"][M.CHECK_MERGE][M.UNKNOWN] == 1 and runner.exit_code(merged) == 3
    assert runner.merge_reports(parts)["overall"] == M.PASS


def test_a_merge_refuses_a_duplicate_part_mixed_slices_and_different_ledgers(offloaded: World, tmp_path: Path) -> None:
    parts = _parts(offloaded, tmp_path)
    with pytest.raises(runner.MergeRefused, match="twice"):
        runner.merge_reports([parts[0], parts[0], parts[1]])
    third = _run(offloaded, tmp_path, TextIndex(), slice=(3, 0), reuse_copies=True, scratch=tmp_path / "third")
    with pytest.raises(runner.MergeRefused, match="different"):
        runner.merge_reports([parts[0], third])
    other = {**parts[1], "ledger": {"rows": 3, "digest": "0" * 64}}
    with pytest.raises(runner.MergeRefused, match="ledger"):
        runner.merge_reports([parts[0], other])
    whole = _run(offloaded, tmp_path, TextIndex(), scratch=tmp_path / "whole")
    with pytest.raises(runner.MergeRefused):
        runner.merge_reports([whole, parts[0]])
    old = {k: v for k, v in parts[1].items() if k != "ledger"}
    with pytest.raises(runner.MergeRefused, match="ledger"):
        runner.merge_reports([parts[0], old])
    assert runner.merge_reports([whole])["overall"] == M.PASS


def _cli(world: World, tmp_path: Path, *extra: str, scratch: Path = None, report: Path = None, mirror: Path = None) -> int:
    return offload_e2e_report.main(["--vault", str(world.vault.root), "--state", str(world.state), "--mirror", str(mirror or tmp_path / "usb" / "vault"),
                                    "--scratch", str(scratch or tmp_path / "scratch"), "--report", str(report or tmp_path / "report.json"), *extra])


@pytest.mark.parametrize("where", ["state", "vault", "mirror"])
def test_a_scratch_or_report_inside_the_install_is_refused_and_nothing_is_written(offloaded: World, tmp_path: Path, where: str,
                                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    inside = {"state": offloaded.state, "vault": offloaded.vault.root, "mirror": tmp_path / "usb" / "vault"}[where] / "x"
    before = sorted(p.name for p in inside.parent.iterdir())
    assert _cli(offloaded, tmp_path, scratch=inside) == 2 and not inside.exists()
    assert _cli(offloaded, tmp_path, report=inside / "report.json") == 2 and not inside.exists()
    assert where in capsys.readouterr().err and sorted(p.name for p in inside.parent.iterdir()) == before
    assert _cli(offloaded, tmp_path, scratch=inside.parent) == 2


def test_a_fresh_run_refuses_a_scratch_folder_an_earlier_run_used(offloaded: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _cli(offloaded, tmp_path, "--sample", "3") != 2
    kept = sorted(str(p) for p in (tmp_path / "scratch").rglob("*"))
    assert _cli(offloaded, tmp_path, "--sample", "3") == 2 and "not empty" in capsys.readouterr().err
    assert sorted(str(p) for p in (tmp_path / "scratch").rglob("*")) == kept


def test_a_reused_scratch_never_trusts_a_restore_an_earlier_part_left(offloaded: World, tmp_path: Path) -> None:
    first = _run(offloaded, tmp_path, TextIndex())
    again = _run(offloaded, tmp_path, TextIndex(), reuse_copies=True)
    assert set(_status(first, M.CHECK_RESTORE).values()) == {M.PASS}
    assert set(_status(again, M.CHECK_RESTORE).values()) == {M.UNKNOWN} and again["overall"] == M.UNKNOWN


def test_resolving_the_default_state_folder_creates_and_renames_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins.sdk import state_lookup

    monkeypatch.setattr(state_lookup.platform_dirs, "data_root", lambda: tmp_path)
    for name in ("CARNIVORE_STATE_DIR", "CLOUDE_STATE_DIR", "CLOUDECODE_STATE_DIR"):
        monkeypatch.delenv(name, raising=False)
    assert state_lookup.default_state_dir() == tmp_path / "Carnivore" and list(tmp_path.iterdir()) == []
    (tmp_path / "CloudeCode").mkdir()
    assert state_lookup.default_state_dir() == tmp_path / "CloudeCode" and sorted(p.name for p in tmp_path.iterdir()) == ["CloudeCode"]
    monkeypatch.setenv("CLOUDE_STATE_DIR", str(tmp_path / "chosen"))
    assert state_lookup.default_state_dir() == tmp_path / "chosen" and not (tmp_path / "chosen").exists()


def test_a_different_case_spelling_of_the_install_folder_is_still_inside_it(offloaded: World, tmp_path: Path) -> None:
    from src.plugins.save.offload.e2e import guards

    odd = offloaded.state.parent / offloaded.state.name.upper()
    if not odd.exists() or not odd.samefile(offloaded.state):
        pytest.skip("this disk tells the two spellings apart")
    assert guards._inside(odd / "new" / "x", offloaded.state) and not guards._inside(tmp_path / "elsewhere", offloaded.state)
    assert _cli(offloaded, tmp_path, scratch=odd / "new") == 2 and not (offloaded.state / "new").exists()


def _write_parts(world: World, tmp_path: Path, **kw) -> List[Path]:
    paths = []
    for rem in (0, 1):
        report = _run(world, tmp_path, TextIndex(), slice=(2, rem), reuse_copies=rem > 0, **kw)
        paths.append(tmp_path / f"part{rem}.json")
        runner.write_report(report, paths[-1])
    return paths


def _merge_cli(world: World, tmp_path: Path, *files: Path) -> int:
    return offload_e2e_report.main(["--vault", str(world.vault.root), "--state", str(world.state), "--mirror", str(tmp_path / "usb" / "vault"),
                                    "--report", str(tmp_path / "merged.json"), "--merge", *map(str, files)])


def test_merge_on_the_command_line_exits_0_3_2_2(offloaded: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first, second = _write_parts(offloaded, tmp_path)
    assert _merge_cli(offloaded, tmp_path, first, second) == 0
    assert _merge_cli(offloaded, tmp_path, first) == 3
    assert _merge_cli(offloaded, tmp_path, first, first, second) == 2
    torn = tmp_path / "torn.json"
    torn.write_text(second.read_text()[:200])
    capsys.readouterr()
    assert _merge_cli(offloaded, tmp_path, first, torn) == 2 and "torn.json" in capsys.readouterr().err
    assert _merge_cli(offloaded, tmp_path, first, tmp_path / "absent.json") == 2
    not_a_report = tmp_path / "list.json"
    not_a_report.write_text("[1, 2]")
    assert _merge_cli(offloaded, tmp_path, first, not_a_report) == 2
    empty_report = tmp_path / "empty.json"
    empty_report.write_text("{}")
    assert _merge_cli(offloaded, tmp_path, empty_report) == 2


def test_a_merge_claims_no_more_than_its_weakest_part(offloaded: World, tmp_path: Path) -> None:
    strong = _run(offloaded, tmp_path, TextIndex(), slice=(2, 0))
    shallow = _run(offloaded, tmp_path, TextIndex(), slice=(2, 1), reuse_copies=True, mirror_deep=False, sample=0)
    merged = runner.merge_reports([strong, shallow])
    assert merged["mirror_deep"] is False
    assert merged["totals"][M.CHECK_RESTORE][M.UNKNOWN] == 1 and merged["overall"] == M.UNKNOWN
    both = runner.merge_reports([strong, _run(offloaded, tmp_path, TextIndex(), slice=(2, 1), reuse_copies=True)])
    assert both["mirror_deep"] is True and both["overall"] == M.PASS


def test_a_symlink_or_a_relative_path_into_the_install_is_seen_as_inside_it(offloaded: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins.save.offload.e2e import guards

    sub = offloaded.vault.root / "sub"
    sub.mkdir(exist_ok=True)
    link = tmp_path / "lnk"
    link.symlink_to(sub)
    assert guards._inside(link / "x", offloaded.vault.root)
    monkeypatch.chdir(sub)
    assert guards._inside(Path("x"), offloaded.vault.root) and not guards._inside(Path("x"), tmp_path / "elsewhere")
    assert _cli(offloaded, tmp_path, scratch=link / "x") == 2 and not (sub / "x").exists()


def test_a_bad_slice_and_an_unknown_verdict_raise_their_own_errors() -> None:
    from src.plugins.save.offload.e2e import model, runner

    for part in ((0, 0), (3, 3), (3, -1)):
        with pytest.raises(runner.BadSlice):
            runner.select_slice([], part)
    with pytest.raises(model.UnknownVerdict):
        model.line("c1", model.CHECK_VAULT, "MAYBE")
