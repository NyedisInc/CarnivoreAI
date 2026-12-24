
from __future__ import annotations

import asyncio
import json
import time
from contextlib import closing
from pathlib import Path

import pytest

from src.core.db import transaction
from src.core.pack.machines import capabilities as caps
from src.core.pack.rollup_import import puller, relay_export, signed, store, v2_export
from src.core.pack.rollup_import.ddl import (
    ACTIVITY_TABLE,
    STATE_TABLE,
    USAGE_TABLE,
)
from src.core.stats import changes, config as stats_config, queries, rollup
from src.core.stats.plugin import live as stats_live, revision, rollup as stats_write
from src.core.stats.store import StatsStore
from src.models.stats import QueryRequest
from tests.python.pack.test_pack_parity_p4_rollup_v2 import V2_CAPS, _wire_v2
from tests.python.pack.test_rollup_import import _source_totals
from tests.python.pack.test_rollup_relay import Node, _held
from tests.python.pack.test_rollup_signed_relay import Mesh


def test_v2_bound_payload_never_starves_live_sections_from_large_conv_meta() -> None:
    base_hour = 1_795_860_000
    conv_meta = {f"zz-new-{i:04d}": ["acct-pro", "primary"] for i in range(50)}
    conv_meta.update({f"aa-old-{i:04d}": ["acct-pro", "primary"] for i in range(1500)})

    usage_5m = [
        [f"c-{i}", base_hour + (i % 12) * 300, "antigravity", "session", "gemini-4-neon-high", "a" * 24,
         "acct-pro", "unknown", 100, 0, 500, 50, 0, 1, 0, "GPU-Box"]
        for i in range(60)
    ]
    activity = [
        ["c-act", base_hour - h * 3600, 3600, "claude", "session", "claude-opus", "a" * 24,
         3600, 1800, 3600, 1, 1, 0, 0, 3600]
        for h in range(36)
    ] + [
        ["c-act", base_hour - h * 3600 + s * 300, 300, "claude", "session", "claude-opus", "a" * 24,
         300, 150, 300, 0, 0, 0, 0, 300]
        for h in range(6)
        for s in range(12)
    ]
    quota = [
        [base_hour - h * 3600, 3600, "claude", "acct-pro", "five_hour", 40.0, base_hour - h * 3600, "ok", 0]
        for h in range(36)
    ] + [
        [base_hour - h * 3600 + s * 300, 300, "claude", "acct-pro", "five_hour", 40.0, base_hour - h * 3600 + s * 300, "ok", 0]
        for h in range(4)
        for s in range(12)
    ]
    conversations = [
        [f"conv-{i}", "a" * 24, "claude-opus", "claude", "session", "acct-pro", "unknown", f"Agent-{i}",
         base_hour - 7200, base_hour, 10000 - i, 500000 - i, 5, None]
        for i in range(100)
    ]
    events = [[f"ev-{i}", base_hour - i * 60, "model_first_seen", "gemini", "{}"] for i in range(50)]
    mcp = [[base_hour - i * 3600, "carnivore", f"tool_{i}", 3, 0, 120] for i in range(80)]
    payload = {
        "conv_meta": conv_meta,
        "usage_5m": usage_5m,
        "activity": activity,
        "quota": quota,
        "conversations": conversations,
        "events": events,
        "coverage": {"earliest_ts": base_hour - 86400, "latest_ts": base_hour, "minute_rows": 500,
                     "unknown_cost_rows": 0, "tracked_sources": 50, "db_bytes": 1024},
        "mcp": mcp,
    }

    max_bytes = 32 * 1024
    bounded = v2_export._bound_payload(payload, max_bytes=max_bytes)
    assert v2_export._canonical_size(bounded) <= max_bytes
    assert len(bounded["usage_5m"]) == len(usage_5m)
    act_hr = [r for r in bounded["activity"] if r[2] == 3600]
    assert len(act_hr) >= 24
    act_5m_hours: dict[int, int] = {}
    for r in bounded["activity"]:
        if r[2] == 300:
            hr = (r[1] // 3600) * 3600
            act_5m_hours[hr] = act_5m_hours.get(hr, 0) + 1
    assert all(cnt == 12 for cnt in act_5m_hours.values())
    assert len([r for r in bounded["quota"] if r[1] == 3600]) >= 24
    assert len(bounded["conversations"]) > 0
    assert len(bounded["events"]) > 0
    assert len(bounded["mcp"]) > 0
    assert bounded["conv_meta"]
    assert all(f"zz-new-{i:04d}" in bounded["conv_meta"] for i in range(50))
    assert len(bounded["conv_meta"]) < len(conv_meta)


def test_empty_model_counters_survive_signed_rollup_and_one_time_restamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stats_config, "get_settings", lambda s: {"enabled": True})
    monkeypatch.setattr(caps, "MESH_BUILD_ON", True)

    mesh = Mesh(tmp_path, "a", "b")
    for name in ("a", "b"):
        _wire_v2(mesh, name)
    a, b = mesh.nodes["a"], mesh.nodes["b"]
    b.pair(a)
    now_ts = int(time.time())
    hour_ts = (now_ts // 3600) * 3600
    proj = "a" * 24

    a.stats.execute(
        "INSERT INTO dim_source (path_key, conversation_id, provider, agent_kind, account_id, subagent_type, first_minute, last_minute) "
        "VALUES (2001, 'agy-conv', 'antigravity', 'session', 'agy-acct', 'unknown', ?, ?)",
        (hour_ts, hour_ts),
    )
    src_id = a.stats.execute("SELECT id FROM dim_source WHERE conversation_id = 'agy-conv'").fetchone()[0]
    batch = stats_write.Batch(src_id)
    batch.add_usage(hour_ts + 60, "gemini-4-neon-high", proj, "v1", (300000, 0, 5000000, 30000), None, 0)
    batch.add_usage(hour_ts + 120, "gemini-4-neon-high", "", "v1", (1000, 0, 0, 500), None, 0)
    batch.add_counter(hour_ts + 60, "", proj, "turns", "", 2)
    batch.add_counter(hour_ts + 60, "", proj, "compactions", "", 1)
    batch.flush(a.stats, {})
    a.stats.commit()

    from src.core.stats import rollup as stats_rollup
    exported = stats_rollup.export_rollup(a.stats, 0)["groups"]
    assert exported
    assert all(r[0] and r[1] for g in exported for r in g["usage"])
    assert all(r[0] and r[1] for g in exported for r in g["counters"])
    allow_exported = stats_rollup.export_rollup(a.stats, 0, allow_projects=frozenset({proj}))["groups"]
    assert len(allow_exported[0]["usage"]) == 1 and allow_exported[0]["usage"][0][1] == proj

    b.clock.now = float(now_ts)
    b.pull(a)
    assert _held(b, a.iid) == _source_totals(a.stats)
    with closing(b.open_db()) as conn:
        models_on_b = {
            r[0] for r in conn.execute(f"SELECT model FROM {USAGE_TABLE} WHERE peer_install_id = ?", (a.iid,))
        }
        assert "gemini-4-neon-high" in models_on_b

    rev_before = revision.current(a.stats)
    with transaction(a.stats):
        a.stats.execute(f"DELETE FROM {revision.TABLE_META} WHERE key = ?", (revision._EMPTY_DIM_RESTAMP_KEY,))
        count_first = revision.restamp_empty_dim_groups(a.stats)
        count_second = revision.restamp_empty_dim_groups(a.stats)
    assert count_first == 1
    assert count_second == 0
    assert revision.current(a.stats) == rev_before + 1


def test_hourly_peer_boundary_slice_matches_origin_on_mid_hour_window(tmp_path: Path) -> None:
    store_b = StatsStore(tmp_path)
    store_b.initialize()
    from src.core.db import connect, db_path_for
    from src.core.db_migration import ensure_db_migrated
    from src.core.federation import peer_hosts

    assert ensure_db_migrated(tmp_path).status == "ok"
    h0 = 1_795_860_000
    h1 = h0 + 3600
    proj = "b" * 24
    peer = "iid-nostromo"

    with closing(connect(db_path_for(tmp_path))) as conn:
        peer_hosts.upsert(conn, install_id=peer, label="nostromo", grant_id="g1", fid="f1", initiator=False)
        with transaction(conn):
            conn.execute(
                f"INSERT INTO {STATE_TABLE} (peer_install_id, revision, scope_digest, pulled_at, updated_at) "
                "VALUES (?, 1, 'd', 1.0, 1.0)",
                (peer,),
            )
            conn.execute(
                f"INSERT INTO {USAGE_TABLE} (peer_install_id, conversation_id, hour, provider, agent_kind, model, project, "
                "input, cache_write, cache_read, output, cost_nano, messages, priced) VALUES "
                "(?, 'c1', ?, 'claude', 'session', 'claude-sonnet', ?, 6000, 0, 0, 0, 60000, 6, 6), "
                "(?, 'c1', ?, 'claude', 'session', 'claude-sonnet', ?, 10000, 0, 0, 0, 100000, 10, 10)",
                (peer, h0, proj, peer, h1, proj),
            )

    start_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(h0 + 1800))
    end_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(h1 + 3600))

    summary_res = queries.execute(store_b, QueryRequest(**{
        "metric": "total_tokens", "operation": "summary",
        "from": start_iso, "to": end_iso, "timezone": "UTC", "scope": "pack",
    }))
    ranking_res = queries.execute(store_b, QueryRequest(**{
        "metric": "total_tokens", "operation": "ranking", "group_by": "model",
        "from": start_iso, "to": end_iso, "timezone": "UTC", "scope": "pack",
    }))
    timeline_res = queries.execute(store_b, QueryRequest(**{
        "metric": "total_tokens", "operation": "timeline",
        "from": start_iso, "to": end_iso, "timezone": "UTC", "scope": "pack",
    }))

    assert summary_res["summary"]["value"] == 13000
    assert ranking_res["ranking"][0]["value"] == 13000
    timeline_total = sum(p["value"] or 0 for p in timeline_res["series"][0]["points"])
    assert timeline_total == 13000


def test_v2_refresh_on_activity_only_tick_and_pack_import_announces_all_pack_metrics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stats_config, "get_settings", lambda s: {"enabled": True})
    monkeypatch.setattr(caps, "MESH_BUILD_ON", True)

    mesh = Mesh(tmp_path, "a", "b")
    for name in ("a", "b"):
        _wire_v2(mesh, name, V2_CAPS)
    a, b = mesh.nodes["a"], mesh.nodes["b"]
    b.pair(a)
    now_ts = int(time.time())
    bucket_5m = (now_ts // 300) * 300
    proj = "c" * 24

    a.stats.execute(
        "INSERT INTO dim_source (path_key, conversation_id, provider, agent_kind, account_id, subagent_type, first_minute, last_minute) "
        "VALUES (3001, 'conv-1', 'claude', 'session', 'acct', 'unknown', ?, ?)",
        (bucket_5m, bucket_5m),
    )
    src_id = a.stats.execute("SELECT id FROM dim_source WHERE conversation_id = 'conv-1'").fetchone()[0]
    batch = stats_write.Batch(src_id)
    batch.add_usage(bucket_5m + 60, "claude-opus", proj, "v1", (10, 0, 0, 5), 100, 1)
    batch.flush(a.stats, {})
    a.stats.execute("UPDATE stats_meta SET value = '10' WHERE key = 'revision'")
    a.stats.commit()

    b.clock.now = float(now_ts)
    snap1 = {"install_id": a.iid, "pipeline_rev": rollup.advertised_revisions(a)}
    assert snap1["pipeline_rev"]["v2"] == snap1["pipeline_rev"]["stats"] + 10
    asyncio.run(b.importer.maybe_pull(a.iid, snap1))
    with closing(b.open_db()) as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {ACTIVITY_TABLE} WHERE peer_install_id = ?", (a.iid,)).fetchone()[0] == 0

    stats_live.add_activity(
        a.stats, bucket_5m, ("local", "claude", "conv-1", proj, "claude-opus", "session"),
        (60.0, 45.0, 60.0, 1, 0, 0.0, 0.0),
    )
    stats_live.add_coverage(a.stats, bucket_5m, 60.0)
    a.stats.execute("UPDATE stats_meta SET value = '11' WHERE key = 'revision'")
    a.stats.commit()

    snap2 = {"install_id": a.iid, "pipeline_rev": rollup.advertised_revisions(a)}
    assert snap2["pipeline_rev"]["stats"] == snap1["pipeline_rev"]["stats"]
    assert snap2["pipeline_rev"]["v2"] == snap1["pipeline_rev"]["v2"] + 1

    b.clock.now += puller.MIN_INTERVAL_SECONDS + 1
    asyncio.run(b.importer.maybe_pull(a.iid, snap2))
    with closing(b.open_db()) as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {ACTIVITY_TABLE} WHERE peer_install_id = ?", (a.iid,)).fetchone()[0] == 0

    b.clock.now += puller.V2_REFRESH_INTERVAL_SECONDS
    relay_export._slow_parts.forget()
    assert relay_export.SLOW_PARTS_SECONDS < puller.V2_REFRESH_INTERVAL_SECONDS
    asyncio.run(b.importer.maybe_pull(a.iid, snap2))
    with closing(b.open_db()) as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {ACTIVITY_TABLE} WHERE peer_install_id = ?", (a.iid,)).fetchone()[0] >= 1

    announced = changes.summarise(
        published_sources=0, activity_metrics=(), live_before={}, live_after={},
        events_before=0, events_after=0, pack_imported=True,
    )
    assert changes.USAGE_METRICS <= announced.metrics
    assert {"working_seconds", "running_seconds", "quota_utilization"} <= announced.metrics
