
from __future__ import annotations

W7 = """
CREATE TABLE work_viewed (
  viewer TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('board', 'file')),
  ref TEXT NOT NULL,
  viewed_at REAL NOT NULL,
  PRIMARY KEY (viewer, kind, ref)
) WITHOUT ROWID;
"""
