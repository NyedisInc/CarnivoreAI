from __future__ import annotations

import sqlite3
import threading
import time

from src.core.stats import pack_queries, pack_scope, project_sql
from src.core.stats.queries import (
    DEADLINE_SECONDS, QueryLimit, _FILTER_COLUMNS, _REAL_USAGE, _account_labels, _allowed_filters, _open_read_ctx,
    _public_dimension, _usage_source, _where,
)
from src.core.stats.project_groups import ProjectGroups
from src.core.stats.store_port import StatsStoreLike
from src.models.stats import StatsFilters

_DIM_LOCK = threading.Lock()
_DIM_INFLIGHT: dict[tuple, threading.Lock] = {}
_DIM_CACHE: dict[tuple, tuple[int, float, dict]] = {}


class InvalidDimensionError(ValueError):
    pass


def _dim_where(table: str, filters: StatsFilters, start: int | None, end: int | None,
               groups: ProjectGroups | None = None) -> tuple[str, list]:
    if start is not None and end is not None:
        return _where(table, filters, start, end, None, groups)
    where, args = "1=1", []
    if table == "minute_usage":
        where += f" AND {_REAL_USAGE}"
    allowed = _allowed_filters(table)
    for key, value in filters.model_dump(exclude_none=True).items():
        if key not in allowed:
            raise InvalidDimensionError(f"{key} is unavailable for {table}")
        if key == "hosts":
            where += f" AND host IN ({','.join('?' * len(value))})"
            args.extend(value)
        elif key == "project" and groups is not None:
            where += f" AND {project_sql.FILTER_SQL}"
            args.extend((value, value))
        else:
            where += f" AND {_FILTER_COLUMNS[key]}=?"
            args.append(value)
    return where, args


def dimensions(store: StatsStoreLike, *, dimension: str, filters: StatsFilters,
               start: int | None, end: int | None, limit: int, cursor: int,
               scope: str = "pack") -> dict:
    if dimension not in _FILTER_COLUMNS:
        raise InvalidDimensionError("unknown dimension")
    filters = pack_scope.normalize_filters_for_self(store, filters)
    table = "quota_minutes" if dimension in ("account_id", "window") else "minute_usage"
    source = _usage_source(filters, dimension) if table == "minute_usage" else table
    groups = project_sql.groups_for_query(store, dimension, filters)
    where, args = _dim_where(table, filters, start, end, groups)
    deadline = time.monotonic() + DEADLINE_SECONDS
    db_path = str(getattr(store, "db_path", id(store)))
    rev = store.revision()
    pack_fp = pack_scope.rollup_fingerprint(store) if scope == "pack" else None
    cache_key = (
        db_path,
        dimension,
        scope,
        pack_fp,
        tuple(sorted(
            (k, tuple(v) if isinstance(v, list) else v)
            for k, v in filters.model_dump(exclude_none=True).items()
        )),
        (start // 60) if start is not None else None,
        (end // 60) if end is not None else None,
        limit,
        cursor,
        groups.signature() if groups is not None else None,
    )
    now_mono = time.monotonic()
    with _DIM_LOCK:
        hit = _DIM_CACHE.get(cache_key)
        if hit is not None and hit[0] == rev and now_mono - hit[1] < 30.0:
            return hit[2]
        dim_lock = _DIM_INFLIGHT.setdefault(cache_key, threading.Lock())
    with dim_lock:
        now_mono = time.monotonic()
        with _DIM_LOCK:
            hit = _DIM_CACHE.get(cache_key)
        if hit is not None and hit[0] == rev and now_mono - hit[1] < 30.0:
            return hit[2]
        account_labels = _account_labels() if dimension == "account_id" else None
        local_counts: dict = {}
        value_column = project_sql.key_expr(groups) if dimension == "project" else dimension
        with _open_read_ctx(store) as db:
            try:
                if groups is not None:
                    project_sql.install(db, groups)
                db.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
                for row in db.execute(
                    f"SELECT {value_column} AS value,COUNT(*) AS count FROM {source} WHERE {where} GROUP BY {value_column}",
                    args,
                ).fetchall():
                    local_counts[row["value"]] = int(row["count"])
            except sqlite3.OperationalError as exc:
                if "interrupted" in str(exc):
                    raise QueryLimit("dimension deadline exceeded") from exc
                raise exc
            finally:
                db.set_progress_handler(None, 0)
        result = pack_queries.merge_dimension_counts(
            store, dimension=dimension, table=table, filters=filters, start=start, end=end,
            limit=limit, cursor=cursor, deadline=deadline, local_counts=local_counts, scope=scope,
            groups=groups, account_labels=account_labels, public_dimension=_public_dimension,
            dim_where_fn=_dim_where,
        )
        with _DIM_LOCK:
            if len(_DIM_CACHE) > 256:
                _DIM_CACHE.clear()
            _DIM_CACHE[cache_key] = (rev, time.monotonic(), result)
        return result
