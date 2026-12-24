
from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

import src.config  # noqa: F401, E402
from fastapi import HTTPException  # noqa: E402

from src.api import pack_machines_routes  # noqa: E402
from src.core.pack.machines import config_state, interim_policy, roster_doc, roster_v2, settings_doc, settings_sign  # noqa: E402
from src.core.relay_identity.device_key import DeviceKey, b64url  # noqa: E402
from tests.python.pack import test_settings_signing as ss, test_takeover as tk, test_takeover_v2 as v2  # noqa: E402
from tests.python.pack.test_roster import ROSTER_CAPS, _inputs, _setup  # noqa: E402
from tests.python.pack.test_settings_signing import IDS, KEYS, PUB, mesh  # noqa: E402

A, B, C = IDS["a"], IDS["b"], IDS["c"]
NEW_CERT = base64.b64encode(b"\x09" * 40).decode()


def _standing_in(tmp_path):
    pack = tk._world(tmp_path, order=("a", "c", "b"), eligible=("b", "c"))
    assert pack["c"].custody.claim()
    pack["b"].custody.standing = lambda: tk._standing()
    assert tk._offer(pack, "b", "c", tk._payload(pack, "c")) and pack["b"].custody.stand_in() and pack["c"].custody.stand_in()
    return pack


def _named(pack, name, master):
    doc = settings_doc.edited(pack[name].custody.settings(), {"master_install_id": master}, IDS[name])
    return doc, settings_sign.sign(doc, KEYS[name], IDS[name]).to_dict()


def _v1(held, signer, change=lambda raw: None, **over):
    raw = {**held.model_dump(), "computers": [c.model_dump() for c in held.computers], "issued_at": held.issued_at + 1, **over}
    change(raw)
    lst = roster_doc.Roster(**raw)
    return roster_doc.to_wire(lst, roster_doc.sign(lst, KEYS[signer], IDS[signer]).to_dict())


def _v2(held, signer, change=lambda raw: None, **over):
    raw = {**held.model_dump(), "computers": [c.model_dump() for c in held.computers], "issued_at": held.issued_at + 1, **over}
    change(raw)
    lst = roster_v2.RosterV2(**raw)
    return roster_v2.to_wire_v2(lst, roster_v2.sign_v2(lst, KEYS[signer], IDS[signer]).to_dict())


def _row(i, **kw):
    return lambda raw: raw["computers"][i].update(kw)


def _extra(raw):
    raw["computers"].append({**raw["computers"][1], "install_id": "iid-new", "cert": NEW_CERT, "takeover_eligible": False})


V1_EDITS = {"pin": _row(0, cert=NEW_CERT), "key": _row(2, fed_public_key=PUB[C]), "next pin": _row(1, next_cert=NEW_CERT), "successor": _row(1, takeover_eligible=False),
            "new computer": _extra, "removed": lambda raw: raw["computers"].pop(2), "home": lambda raw: raw.update(home=C)}


def test_a_stand_in_cannot_say_who_the_alpha_is(tmp_path):
    pack = _standing_in(tmp_path)
    pack["refused"].clear()
    for master in (A, B):
        doc, sig = _named(pack, "c", master)
        assert pack["b"].custody.merge(doc.model_dump(mode="json"), sig, C) is False
        assert tk._master(pack, "b") == C
    assert [(n, o, m) for n, _s, o, m in pack["refused"]] == [("b", "stand_in", A), ("b", "stand_in", B)]
    doc, sig = _named(pack, "c", C)
    assert pack["b"].custody.merge(doc.model_dump(mode="json"), sig, C) is True


@pytest.mark.parametrize("edit", sorted(V1_EDITS))
def test_the_v1_list_check_asks_who_signed_it(tmp_path, edit):
    pack = _standing_in(tmp_path)
    b = pack["b"].custody
    held = b.roster()
    newer = {"generation": held.generation + 1}
    assert b.merge_roster(_v1(held, "c", V1_EDITS[edit], **newer), C) is False
    doc, sig = _named(pack, "c", A)
    pack["b"].state.save_settings(doc, sig, signed_mode=True)
    assert not b.interim()
    assert b.merge_roster(_v1(held, "c", V1_EDITS[edit], alpha=A, **newer), C) is False
    assert b.roster() == held
    assert b.merge_roster(_v1(held, "c", alpha=A, **newer), C) is True


def test_a_stand_ins_list_names_no_other_alpha(tmp_path):
    pack = _standing_in(tmp_path)
    b = pack["b"].custody
    held = b.roster()
    for other in (A, B):
        assert b.merge_roster(_v1(held, "c", alpha=other, generation=held.generation + 1), C) is False
    assert b.roster() == held and b.stand_in()


@pytest.mark.parametrize("home_is_back", [False, True])
def test_the_v2_list_check_asks_who_signed_it(monkeypatch, tmp_path, home_is_back):
    pack, _inputs18 = v2._world(monkeypatch, tmp_path)
    b, a = pack["b"].custody, pack["a"].custody
    assert b.merge_roster_v2(v2._adopt_claim(pack), C) is True and b.roster_v2().alpha == C
    held = b.roster_v2()
    if home_is_back:
        a.takeover_on = b.takeover_on = lambda: True
        for _ in range(3):
            assert a.reclaim_home()
        assert b.merge(*a.outgoing(), A, a.roster_wire()) and b.settings().master_install_id == A
    else:
        doc, sig = _named(pack, "c", A)
        pack["b"].state.save_settings(doc, sig, signed_mode=True)
    before = b.state.stored_roster_v2()
    edits = {"login": _row(1, may_receive_logins=not held.computers[1].may_receive_logins), "pin": _row(0, cert=NEW_CERT), "one way": _row(1, one_way=not held.computers[1].one_way),
             "home": lambda raw: raw.update(home=C), "removed": lambda raw: raw["computers"].pop(5)}
    for name, change in edits.items():
        for alpha in (A, C):
            assert b.merge_roster_v2(_v2(held, "c", change, alpha=alpha, generation=b.settings().rev[0]), C) is False, (name, alpha)
    assert b.state.stored_roster_v2() == before
    if home_is_back:
        assert b.merge_roster_v2(a.roster_v2_wire(), A) is True and b.roster_v2().alpha == A


def test_the_owners_hand_over_on_a_stand_in_is_refused_in_words(tmp_path, monkeypatch):
    pack = _standing_in(tmp_path)
    rt = pack["c"]
    rt.resolve, rt.kick = (lambda name, peers: IDS[name]), (lambda: None)
    monkeypatch.setattr(pack_machines_routes, "_wired", lambda: SimpleNamespace(runtime=rt, peers=lambda: []))

    async def view():
        return {"ok": True}

    monkeypatch.setattr(pack_machines_routes, "machines_view", view)
    put = lambda name: asyncio.run(pack_machines_routes.put_master(pack_machines_routes.MasterBody(machine=name), None))  # noqa: E731
    before = tk._payload(pack, "c")
    with pytest.raises(HTTPException) as refused:
        put("b")
    assert refused.value.status_code == 409 and refused.value.detail["code"] == "alpha_stand_in"
    assert tk._payload(pack, "c") == before
    catalog = Path("client/js/i18n/catalog.en.js").read_text()
    assert "'api.error.alpha_stand_in'" in catalog and "'app_alert.pack_skills.settings_refused.detail.stand_in'" in catalog
    assert put("c") == {"ok": True}
    assert rt.custody.confirm_local() and pack["b"].custody.confirm_local()
    assert put("b") == {"ok": True}
    assert tk._offer(pack, "b", "c", tk._payload(pack, "c")) and tk._master(pack, "b") == B


def test_the_home_comes_back_by_itself_and_its_edits_land(tmp_path):
    pack = _standing_in(tmp_path)
    b, c, a = pack["b"].custody, pack["c"].custody, pack["a"].custody
    doc, sig = _named(pack, "c", A)
    assert b.merge(doc.model_dump(mode="json"), sig, C) is False
    moved = _v1(b.roster(), "c", _row(1, addresses=["10.9.9.9"]))
    assert b.merge_roster(moved, C) is True and tuple(b.roster().entry(b.roster().computers[1].install_id).addresses) == ("10.9.9.9",)
    a.merge(*tk._payload(pack, "c")[:2], C, tk._payload(pack, "c")[2])
    assert a.reclaim_home()
    back = tk._payload(pack, "a")
    assert tk._offer(pack, "c", "a", back) and tk._offer(pack, "b", "a", back, sender="c")
    assert tk._master(pack, "b") == tk._master(pack, "c") == A and not b.interim() and not c.interim()
    for names in (("a", "b"), ("a", "b", "c")):
        assert pack["a"].refresh_roster(_inputs(names)).startswith("bump:")
        b.merge(*a.outgoing(), A, a.roster_wire())
        b.merge_roster(a.roster_wire(), A)
        assert {x.install_id for x in b.roster().computers} == {IDS[n] for n in names}


@pytest.mark.parametrize("order", ["document first", "list first", "through another computer, later"])
def test_a_planned_hand_over_with_takeover_off(tmp_path, order):
    pack = _setup(tmp_path, {n: ROSTER_CAPS for n in IDS})
    pack["a"].refresh_roster(_inputs())
    mesh(pack)
    assert not pack["b"].custody.takeover_on()
    pack["a"].edit_settings({"master_install_id": C})
    doc, sig, wire = tk._payload(pack, "a")
    b, c = pack["b"].custody, pack["c"].custody
    assert c.merge(doc, sig, A, wire) and c.merge_roster(wire, A)
    if order == "list first":
        assert b.merge_roster(wire, A) and not b.stand_in()
        assert b.merge(doc, sig, A)
    elif order == "document first":
        assert b.merge(doc, sig, A) and b.merge_roster(wire, A)
    else:
        doc, sig, wire = tk._payload(pack, "c")
        assert b.merge(doc, sig, C, wire) and b.merge_roster(wire, C)
    assert tk._master(pack, "b") == C and b.roster().alpha == b.roster().home == C and not b.interim()
    assert pack["c"].refresh_roster(_inputs(("b", "c"))).startswith("bump:")
    assert b.merge(*c.outgoing(), C) and b.merge_roster(c.roster_wire(), C) and len(b.roster().computers) == 2
    pack["c"].edit_settings({"master_install_id": B})
    assert b.merge(*c.outgoing(), C) and b.merge_roster(c.roster_wire(), C) and not b.interim() and b.content_alpha() == B


def test_an_old_confirm_does_not_shut_the_home_out(tmp_path):
    pack = _standing_in(tmp_path)
    b, c, a = pack["b"].custody, pack["c"].custody, pack["a"].custody
    assert b.confirm_local() and c.confirm_local()
    assert b.merge_roster(_v1(b.roster(), "a", _row(1, cert=NEW_CERT), alpha=A), A) is False
    assert pack["c"].refresh_roster(_inputs(b={"addresses": ("10.0.0.7",)}, a={"cert": b"\x07" * 40})).startswith("bump:")
    assert b.merge(*c.outgoing(), C) and b.merge_roster(c.roster_wire(), C)
    pack["c"].edit_settings({"master_install_id": A})
    assert b.merge(*c.outgoing(), C, c.roster_wire()) and b.roster() == c.roster()
    pack["a"].state.save_settings(c.settings(), c.outgoing()[1], signed_mode=True)
    pack["a"].state.save_roster(c.roster_wire())
    assert tk._master(pack, "b") == tk._master(pack, "a") == A
    assert b.home_state().home_override is None and c.home_state().home_override is None
    assert pack["a"].refresh_roster(_inputs(("a", "b"))).startswith("bump:")
    assert b.merge(*a.outgoing(), A) and b.merge_roster(a.roster_wire(), A) and len(b.roster().computers) == 2


D = "install-d"


def _four(tmp_path, monkeypatch):
    key = DeviceKey.from_seed(bytes([4]) * 32)
    for table, name, value in ((ss.IDS, "d", D), (ss.LABELS, "d", "fourth"), (ss.KEYS, "d", key), (ss.PUB, D, b64url(key.raw_pub))):
        monkeypatch.setitem(table, name, value)
    pack = _setup(tmp_path, {n: v2.V2_CAPS for n in IDS})
    names = ("a", "c", "d", "b")
    pack["a"].refresh_roster(_inputs(names, **{n: {"capabilities": tuple(v2.V2_CAPS)} for n in names}), order=[IDS[n] for n in names], eligible={C: True, D: True})
    mesh(pack, 4)
    for n in IDS:
        pack[n].custody.takeover_on, pack[n].custody.standing = (lambda: True), (lambda: tk._standing())
        assert pack[n].custody.roster_v2().alpha == A
    return pack


def _follow(pack, leader, *names, v2_too=True):
    lead = pack[leader].custody
    for n in names:
        cust = pack[n].custody
        assert tk._offer(pack, n, leader, tk._payload(pack, leader)), n
        cust.merge_roster(lead.roster_wire(), IDS[leader])
        if v2_too:
            cust.merge_roster_v2(lead.roster_v2_wire(), IDS[leader])
        assert cust.settings() == lead.settings() and cust.roster() == lead.roster() and (cust.roster_v2() == lead.roster_v2()) is v2_too, n


def _confirmed_then_gave_up(pack, heir):
    assert pack["c"].custody.claim()
    _follow(pack, "c", "b", "d")
    assert all(pack[n].custody.confirm_local() for n in ("b", "c", "d"))
    pack["c"].edit_settings({"master_install_id": heir})
    _follow(pack, "c", "b", "d")


def _c_names_itself(pack):
    b = pack["b"].custody
    base = b.settings().model_copy(update={"rev": (b.settings().rev[0] + 5, D)})
    doc = settings_doc.edited(base, {"master_install_id": C}, C)

    def evil(raw):
        _row(0, cert=NEW_CERT, fed_public_key=PUB[C])(raw)
        _extra(raw)

    def evil_v2(raw):
        evil(raw)
        raw["computers"][-1]["may_receive_logins"] = True

    over = {"alpha": C, "generation": doc.rev[0]}
    payload = (doc.model_dump(mode="json"), settings_sign.sign(doc, KEYS["c"], C).to_dict(), _v1(b.roster(), "c", evil, **over))
    return payload, _v2(b.roster_v2(), "c", evil_v2, **over)


@pytest.mark.parametrize("how", ["given back to the home", "handed to another successor", "stored by an older version"])
def test_a_confirm_ends_when_the_confirmed_computer_gives_the_role_up(tmp_path, monkeypatch, how):
    pack = _four(tmp_path, monkeypatch)
    b, c = pack["b"].custody, pack["c"].custody
    takes_it_back = False
    if how == "stored by an older version":
        assert pack["b"].state.save_takeover_state(C, None)
    else:
        _confirmed_then_gave_up(pack, A if how.startswith("given") else D)
        takes_it_back = interim_policy.reclaim_due(self_id=C, roster=c.roster(), state=c.home_state(), master=c.settings().master_install_id, linked_seconds=9999.0)
    if b.settings().master_install_id == A:
        assert pack["d"].custody.claim()
        _follow(pack, "d", "b")
    assert b.settings().master_install_id == D and b.interim()
    before = (b.settings(), b.roster(), b.state.stored_roster_v2())
    b.standing = lambda: tk._standing(reachable=("d",), claim=("d",))
    payload, wire_v2 = _c_names_itself(pack)
    assert tk._offer(pack, "b", "c", payload) is False
    assert b.merge_roster(payload[2], C) is False and b.merge_roster_v2(wire_v2, C) is False
    assert (b.settings(), b.roster(), b.state.stored_roster_v2()) == before
    assert b.home_state().home_override is None and not takes_it_back
    b.standing = lambda: tk._standing()
    pack["c"].state.save_settings(b.settings(), pack["b"].state.settings_signature(), signed_mode=True)
    pack["c"].state.save_roster(b.roster_wire())
    assert c.claim() and tk._offer(pack, "b", "c", tk._payload(pack, "c")) and tk._master(pack, "b") == C and b.stand_in()


def _exchange(pack, *awake):
    async def run():
        for _ in range(3):
            for n in awake:
                for peer, post, caps in pack[n]._connected():
                    if peer in {IDS[x] for x in awake}:
                        await pack[n].beat(peer, post, caps)
    asyncio.run(run())


@pytest.mark.parametrize("heir", ["b", "d"])
def test_a_confirmed_computers_last_edit_arrives_with_its_hand_over(tmp_path, monkeypatch, heir):
    pack = _four(tmp_path, monkeypatch)
    b, c = pack["b"].custody, pack["c"].custody
    assert c.claim()
    _follow(pack, "c", "b", "d")
    assert all(pack[n].custody.confirm_local() for n in ("b", "c", "d"))
    caps = {"capabilities": tuple(v2.V2_CAPS)}
    left = lambda **over: _inputs(("c", "d", "b"), **{n: {**caps, **over.get(n, {})} for n in ("c", "d", "b")})  # noqa: E731
    assert pack["c"].refresh_roster(left(d={"cert": b"\x09" * 40})) == "bump:membership"
    if heir == "d":
        _exchange(pack, "c", "d")
    pack["c"].edit_settings({"master_install_id": IDS[heir]})
    _exchange(pack, "c", "d")
    assert b.settings().master_install_id == C and b.roster().entry(A) is not None
    _exchange(pack, "c", "d", "b")
    assert {tk._master(pack, n) for n in "bcd"} == {IDS[heir]}
    assert b.roster() == c.roster() and b.roster().order() == [C, D, B] and b.roster().entry(D).cert == NEW_CERT
    assert [x.install_id for x in b.held_lists()[0].computers] == [C, D, B]
    assert b.home_state().home_override is None
    late = _v1(b.roster(), "c", lambda raw: raw["computers"].pop(1 if heir == "b" else 2), generation=b.settings().rev[0])
    assert b.merge_roster(late, C) is False
    assert all(pack[n].custody.confirm_local() for n in ("b", "c", "d"))
    assert pack[heir].refresh_roster(left(d={"cert": b"\x08" * 40})).startswith("bump:")
    _exchange(pack, "c", "d", "b")
    lead = pack[heir].custody
    assert not lead.link_switches_unknown and lead.roster_v2().generation == lead.roster().generation == lead.settings().rev[0]
    for n in ("b", "c", "d"):
        assert (pack[n].custody.roster(), pack[n].custody.roster_v2()) == (lead.roster(), lead.roster_v2()) and lead.roster().order() == lead.roster_v2().order() == [C, D, B]


def test_only_what_the_v1_list_says_too_is_taken_from_a_hand_overs_v2_list(tmp_path, monkeypatch):
    pack = _four(tmp_path, monkeypatch)
    b, c = pack["b"].custody, pack["c"].custody
    assert c.claim()
    _follow(pack, "c", "b", "d")
    assert all(pack[n].custody.confirm_local() for n in ("b", "c", "d"))
    before = b.roster_v2()
    caps = {"capabilities": tuple(v2.V2_CAPS)}
    assert pack["c"].refresh_roster(_inputs(("c", "d", "b"), c=caps, b=caps, d={**caps, "cert": b"\x09" * 40})) == "bump:membership"
    pack["c"].edit_settings({"master_install_id": D})
    assert b.merge(*c.outgoing(), C) is False and tk._master(pack, "b") == C
    assert tk._offer(pack, "b", "c", tk._payload(pack, "c")) and b.roster() == c.roster()
    honest = c.roster_v2()
    edits = {"login": _row(1, may_receive_logins=True), "one way": _row(1, one_way=True), "link switch": _row(2, link_peers=False), "pin": _row(1, cert=base64.b64encode(b"\x07" * 40).decode()),
             "successor": _row(2, takeover_eligible=True), "new computer": _extra, "removed": lambda raw: raw["computers"].pop(2), "home": lambda raw: raw.update(home=C),
             "the removed one again": lambda raw: raw["computers"].append(before.entry(A).model_dump()),
             "the old list": lambda raw: raw.update(computers=[x.model_dump() for x in before.computers])}
    for name, change in edits.items():
        assert b.merge_roster_v2(_v2(honest, "c", change), C) is False, name
        b.state._commit_many({config_state.V2_OUTDATED_KEY: None})
    assert b.roster_v2() == before
    assert b.merge_roster_v2(c.roster_v2_wire(), C) is True and b.roster_v2() == honest


@pytest.mark.parametrize("removed", [A, "iid-003", None])
def test_in_a_pack_of_more_than_16_a_hand_overs_v2_list_brings_no_removed_computer_back(monkeypatch, tmp_path, removed):
    pack, inputs = v2._world(monkeypatch, tmp_path)
    b, c = pack["b"].custody, pack["c"].custody
    assert b.merge_roster_v2(v2._adopt_claim(pack), C) is True
    assert all(pack[n].custody.confirm_local() for n in ("b", "c"))

    def edit(rows, **over):
        assert pack["c"].refresh_roster(rows, **over).startswith("bump:")
        return tk._payload(pack, "c"), c.roster_v2_wire()

    late = inputs[7].install_id
    for payload, wire in (edit(inputs[:4]), edit(inputs, order=[late] + [i.install_id for i in inputs if i.install_id != late])):
        assert tk._offer(pack, "b", "c", payload) and b.merge_roster(payload[2], C) and b.merge_roster_v2(wire, C)
    old = b.roster_v2()
    assert len(old.computers) == 18 and old.order()[0] == late and b.roster().order() == [i.install_id for i in inputs[:4]]
    if removed:
        edit([i for i in inputs if i.install_id != removed])
    pack["c"].edit_settings({"master_install_id": B})
    assert tk._offer(pack, "b", "c", tk._payload(pack, "c")) and tk._master(pack, "b") == B and b.roster() == c.roster()
    if removed:
        assert b.merge_roster_v2(_v2(old, "c", alpha=B, generation=b.roster().generation), C) is False
        assert b.held_lists()[0].entry(removed) is None
        rows = [i for i in inputs if i.install_id != removed]
        assert b.confirm_local() and pack["b"].refresh_roster(rows, link_peers={late: True}).startswith("bump:")
        assert b.roster_v2().order() == [i for i in old.order() if i != removed] and b.roster_v2().entry(C).takeover_eligible
    else:
        assert b.merge_roster_v2(c.roster_v2_wire(), C) is True and b.held_lists()[0].order() == old.order()


@pytest.mark.parametrize("signer", ["c", "d"])
@pytest.mark.parametrize("edit", ["a removed, d's pin moved", "a's logins taken away"])
def test_an_old_v2_list_signed_again_never_beats_the_newer_v1_list(tmp_path, monkeypatch, edit, signer):
    pack = _four(tmp_path, monkeypatch)
    b, d, caps = pack["b"].custody, pack["d"].custody, {"capabilities": tuple(v2.V2_CAPS)}
    names = ("a", "c", "d", "b")
    assert pack["a"].refresh_roster(_inputs(names, **{**{n: caps for n in names}, "a": {**caps, "may_receive_logins": True}})) == "bump:authority"
    mesh(pack, 4)
    assert pack["c"].custody.claim()
    _follow(pack, "c", "d")
    _follow(pack, "c", "b", v2_too=signer == "c")
    assert all(pack[n].custody.confirm_local() for n in ("b", "c", "d"))
    old = b.roster_v2()
    assert old.alpha == (C if signer == "c" else A) and old.entry(A).may_receive_logins
    if edit.startswith("a removed"):
        names = names[1:]
    left = lambda pin: _inputs(names, **{**{n: caps for n in names}, "d": {**caps, "cert": pin * 40}})  # noqa: E731
    assert pack["c"].refresh_roster(left(b"\x09" if len(names) == 3 else b"\x03")) == ("bump:membership" if len(names) == 3 else "bump:authority")
    for _ in range(2):
        _follow(pack, "c", "d")
        _follow(pack, "c", "b", v2_too=False)
        if tk._master(pack, "b") == C:
            pack["c"].edit_settings({"master_install_id": D})
    assert b.stand_in() and b.held_lists()[0] == b.roster() and b.roster_v2() == old
    assert b.merge_roster_v2(_v2(old, signer, alpha=D, generation=b.settings().rev[0]), IDS[signer]) is False
    assert b.held_lists()[0] == b.roster() and b.roster_v2() == old
    assert all(pack[n].custody.confirm_local() for n in ("b", "d"))
    assert pack["d"].refresh_roster(left(b"\x08")) == "bump:pins"
    _follow(pack, "d", "b")
    assert b.held_lists()[0] == d.roster_v2() and not any(x.may_receive_logins for x in b.held_lists()[0].computers) and b.roster().order() == [IDS[n] for n in names]


@pytest.mark.parametrize("change", ["logins taken away", "one way set", "link switched off"])
def test_a_list_missed_while_asleep_is_not_undone_after_the_hand_over(tmp_path, monkeypatch, change):
    pack = _four(tmp_path, monkeypatch)
    b, names, caps = pack["b"].custody, ("a", "c", "d", "b"), {"capabilities": tuple(v2.V2_CAPS)}
    rows = lambda **a_row: _inputs(names, **{**{n: caps for n in names}, "a": {**caps, **a_row}})  # noqa: E731
    before, after = {"logins taken away": ({"may_receive_logins": True}, {}), "one way set": ({}, {"one_way": True})}.get(change, ({}, {}))
    if before:
        assert pack["a"].refresh_roster(rows(**before)) == "bump:authority"
        mesh(pack, 4)
    assert pack["c"].custody.claim()
    _follow(pack, "c", "d", "b")
    assert all(pack[n].custody.confirm_local() for n in ("b", "c", "d"))
    old = b.roster_v2()
    assert pack["c"].refresh_roster(rows(**after), **({} if before or after else {"link_peers": {A: False}})).startswith("bump:")
    _follow(pack, "c", "d")
    pack["c"].edit_settings({"master_install_id": D})
    _follow(pack, "c", "d")
    _follow(pack, "d", "b", v2_too=False)
    assert b.merge_roster_v2(pack["d"].custody.roster_v2_wire(), D) is False and b.held_lists()[0] == b.roster()
    for signer in ("c", "d"):
        assert b.merge_roster_v2(_v2(old, signer, alpha=D, generation=b.settings().rev[0]), IDS[signer]) is False
    assert b.held_lists()[0] == b.roster() and b.roster_v2() == old
    assert all(pack[n].custody.confirm_local() for n in ("b", "d"))
    assert pack["d"].refresh_roster(_inputs(names, **{**{n: caps for n in names}, "a": {**caps, **after}, "c": {**caps, "cert": b"\x08" * 40}})) == "bump:pins"
    _follow(pack, "d", "b")
    was, now = old.entry(A), b.held_lists()[0].entry(A)
    assert b.held_lists()[0] == b.roster_v2() and (was.may_receive_logins, was.one_way, was.link_peers) != (now.may_receive_logins, now.one_way, now.link_peers)


def test_a_removal_missed_in_a_pack_of_more_than_16_is_not_undone_after_the_hand_over(monkeypatch, tmp_path):
    pack, inputs = v2._world(monkeypatch, tmp_path)
    b, c, gone = pack["b"].custody, pack["c"].custody, inputs[17].install_id
    assert b.merge_roster_v2(v2._adopt_claim(pack), C) is True
    assert all(pack[n].custody.confirm_local() for n in ("b", "c"))
    old = b.roster_v2()
    assert old.entry(gone) and not b.roster().entry(gone)
    assert pack["c"].refresh_roster([i for i in inputs if i.install_id != gone]).startswith("bump:")
    pack["c"].edit_settings({"master_install_id": B})
    assert tk._offer(pack, "b", "c", tk._payload(pack, "c")) and b.roster() == c.roster()
    assert b.merge_roster_v2(c.roster_v2_wire(), C) is False
    assert b.merge_roster_v2(_v2(old, "c", alpha=B, generation=b.roster().generation), C) is False
    assert b.held_lists()[0].entry(gone) is None


def test_a_successors_v2_list_is_taken_in_a_pack_that_shrank(monkeypatch, tmp_path):
    pack, inputs = v2._world(monkeypatch, tmp_path)
    a, b, late = pack["a"], pack["b"].custody, inputs[7].install_id
    assert a.refresh_roster(inputs, order=[late] + [i.install_id for i in inputs if i.install_id != late]).startswith("bump:")
    assert a.refresh_roster([i for i in inputs if i.install_id in (A, B, C, late)]) == "bump:membership"
    mesh(pack, 4)
    assert b.roster().order() != b.roster_v2().order() and set(b.roster().order()) == set(b.roster_v2().order()) == {A, B, C, late}
    assert b.merge_roster_v2(v2._adopt_claim(pack), C) is True
    assert b.stand_in() and b.held_lists()[0] == pack["c"].custody.roster_v2()


def test_a_confirm_does_not_survive_leaving_the_pack(tmp_path):
    pack = _standing_in(tmp_path)
    b = pack["b"].custody
    assert b.confirm_local() and b.home_state().home_override == C
    assert b.clear_roster() and b.home_state() == interim_policy.HomeState()


@pytest.mark.parametrize("path", ["plain", "takeover"])
def test_a_document_judged_before_another_landed_is_not_stored_over_it(tmp_path, monkeypatch, path):
    pack = _standing_in(tmp_path) if path == "plain" else tk._world(tmp_path, order=("a", "c", "b"), eligible=("b", "c"))
    a, b, c = (pack[n].custody for n in "abc")
    if path == "plain":
        doc, sig = _named(pack, "c", B)
        late = (doc.model_dump(mode="json"), sig, None)
        assert a.reclaim_home() and a.reclaim_home()
    else:
        assert c.claim()
        b.standing = lambda: tk._standing()
        late = tk._payload(pack, "c")
        a.mint({}, strict=True)
    landing, judge = [tk._payload(pack, "a")], settings_sign.judge

    def slow_judge(**kw):
        verdict = judge(**kw)
        if landing:
            assert tk._offer(pack, "b", "a", landing.pop())
        return verdict

    monkeypatch.setattr(settings_sign, "judge", slow_judge)
    assert tk._offer(pack, "b", "c", late) is False
    assert tk._master(pack, "b") == A and b.settings() == a.settings()


def test_a_stand_ins_list_never_runs_ahead_of_the_settings(monkeypatch, tmp_path):
    pack, _inputs18 = v2._world(monkeypatch, tmp_path)
    a, b = pack["a"].custody, pack["b"].custody
    claim_v2 = v2._adopt_claim(pack)
    ahead = b.settings().rev[0] + 1
    held_v1, held_v2 = b.roster(), b.roster_v2()
    assert b.merge_roster(_v1(held_v1, "c", _row(1, addresses=["10.9.9.9"]), generation=ahead), C) is False and b.roster() == held_v1
    assert b.merge_roster_v2(_v2(held_v2, "c", _row(1, addresses=["10.9.9.9"]), alpha=C, generation=2 ** 60), C) is False and b.roster_v2() == held_v2
    assert b.merge_roster(_v1(held_v1, "c", _row(1, addresses=["10.9.9.9"])), C) is True and b.merge_roster_v2(claim_v2, C) is True
    a.takeover_on = b.takeover_on = lambda: True
    for _ in range(3):
        assert a.reclaim_home()
    assert b.merge(*a.outgoing(), A, a.roster_wire()) and b.merge_roster_v2(a.roster_v2_wire(), A) and b.roster_v2().alpha == A
