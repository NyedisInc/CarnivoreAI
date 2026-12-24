
from __future__ import annotations

import json
from typing import Any, Dict, Mapping

FIELD = "waited_on_by"

SELECT_COL = ("(SELECT json_group_array(json_object('id', t.id, 'title', COALESCE(NULLIF(t.title, ''), t.text))) "
              "FROM work_item_waits w JOIN work_items t ON t.id = w.item_id "
              "WHERE w.status IN ('active', 'escalated') AND w.legacy = 0 AND w.check_kind = 'item_state' "
              "AND json_extract(w.check_json, '$.item') = work_items.id AND t.deleted = 0) AS waited_on_by_json")


def wire(row: Mapping[str, Any]) -> Dict[str, Any]:
    if "waited_on_by_json" not in row.keys() or not row["waited_on_by_json"]:
        return {}
    waiters = [w for w in json.loads(row["waited_on_by_json"]) if w.get("id") is not None]
    return {FIELD: waiters} if waiters else {}
