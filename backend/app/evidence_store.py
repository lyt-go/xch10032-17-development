"""跨期公报证据卷台账：独立于 18 个通用模块的 SQLite 集合存储。

每个集合（证据卷、观测、回执、复核、下载请求、补卷申请、审计）以
JSON 文本存一行，写操作在全局锁内完成，避免与通用 ``app.store`` 的
模块表互相干扰。数据库路径可用环境变量 ``WORKBENCH_EVIDENCE_DB`` 覆盖
（验收脚本据此使用一次性临时库）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.evidence_seed import SEED_EVIDENCE

_BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DB = _BACKEND_DIR / "runtime" / "evidence" / "evidence.sqlite3"


class EvidenceStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or os.environ.get("WORKBENCH_EVIDENCE_DB", DEFAULT_DB))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS ev_collection ("
            "name TEXT PRIMARY KEY, records TEXT NOT NULL)"
        )
        self._conn.executemany(
            "INSERT OR IGNORE INTO ev_collection VALUES (?, ?)",
            [
                (name, json.dumps(rows, ensure_ascii=False))
                for name, rows in SEED_EVIDENCE.items()
            ],
        )
        self._conn.commit()

    # ---- 基础读写 ----

    def load(self, collection: str) -> list[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT records FROM ev_collection WHERE name=?", (collection,)
            ).fetchone()
        return json.loads(row[0]) if row else []

    def save(self, collection: str, rows: list[dict[str, Any]]) -> None:
        payload = json.dumps(rows, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO ev_collection(name, records) VALUES (?, ?) "
                "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                (collection, payload),
            )
            self._conn.commit()

    @contextmanager
    def edit(self, collection: str) -> Iterator[list[dict[str, Any]]]:
        """在锁内取出集合列表，调用方原地修改，退出时整体写回。"""
        with self._lock:
            rows = self.load(collection)
            yield rows
            self.save(collection, rows)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """多集合一致性变更的临界区（演示场景使用，崩溃恢复非目标）。"""
        with self._lock:
            yield

    def next_id(self, collection: str) -> int:
        return max((int(row.get("id", 0)) for row in self.load(collection)), default=0) + 1

    def close(self) -> None:
        with self._lock:
            self._conn.close()


evidence_store = EvidenceStore()
