
from __future__ import annotations

W6 = """
ALTER TABLE work_messages ADD COLUMN closed_open INTEGER NOT NULL DEFAULT 0;
ALTER TABLE work_messages ADD COLUMN retell_mark TEXT NOT NULL DEFAULT '';
ALTER TABLE work_messages ADD COLUMN retell_next_at REAL;
ALTER TABLE work_messages ADD COLUMN retell_n INTEGER NOT NULL DEFAULT 0;
ALTER TABLE work_item_waits ADD COLUMN nudged_at REAL;
CREATE INDEX work_messages_retell ON work_messages (retell_next_at) WHERE retell_mark = 'pending';
"""
