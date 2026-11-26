#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Chat persistence — SQLite 读写层。

管理 chat_sessions / chat_messages 两张持久化表。
与 memory_store.py 配合使用：memory_store 是运行时兼容层（内存缓存），
chat_persistence 是进程重启后的事实来源。

表结构见 doc/zleap_lite_chat_persistence_plan.md
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

CHAT_PERSISTENCE_SCHEMA_VERSION = 3


def _db_path() -> Path:
    """返回 SQLite 文件路径（与 preference_memory 共用）。"""
    return Path(__file__).resolve().parent.parent / "data" / "memory.sqlite3"


def runtime_db_path() -> Path:
    """公开访问器：运行期共享的 SQLite 文件（会话、对比、卡片、账号同库）。"""
    return _db_path()


@contextmanager
def _conn():
    db_path = _db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Create the v3 runtime schema and purge incompatible chat history once."""
    with _conn() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS app_schema_metadata "
            "(component TEXT PRIMARY KEY, version INTEGER NOT NULL)"
        )
        version_row = conn.execute(
            "SELECT version FROM app_schema_metadata WHERE component = 'chat_runtime'"
        ).fetchone()
        existing_tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        legacy_tables = {
            "chat_sessions",
            "chat_messages",
            "retrieval_comparison_results",
            "choice_prompts",
        }
        if existing_tables.intersection(legacy_tables) and (
            version_row is None
            or int(version_row["version"]) < CHAT_PERSISTENCE_SCHEMA_VERSION
        ):
            # v1/v2 messages and comparison rows used the retired local-model
            # contract.  They are intentionally not migrated into v3 memory.
            conn.execute("PRAGMA foreign_keys=OFF")
            for table in legacy_tables:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
            conn.execute("PRAGMA foreign_keys=ON")

        conn.executescript("""
        CREATE TABLE IF NOT EXISTS chat_sessions (
          id TEXT PRIMARY KEY,
          title TEXT,
          retrieval_backend TEXT NOT NULL DEFAULT 'kg',
          status TEXT NOT NULL DEFAULT 'active',
          recipe_context_json TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          archived_at TEXT
        );

        CREATE INDEX IF NOT EXISTS chat_sessions_status_updated_idx
          ON chat_sessions (status, updated_at DESC);

        CREATE TABLE IF NOT EXISTS chat_messages (
          id TEXT PRIMARY KEY,
          session_id TEXT NOT NULL,
          role TEXT NOT NULL,
          content TEXT NOT NULL,
          rag_trace_json TEXT,
          created_at TEXT NOT NULL,
          deleted_at TEXT,
          FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS chat_messages_session_created_idx
          ON chat_messages (session_id, created_at);

        CREATE TABLE IF NOT EXISTS retrieval_comparison_results (
          comparison_id TEXT NOT NULL,
          retrieval_backend TEXT NOT NULL,
          question TEXT NOT NULL,
          answer TEXT NOT NULL,
          session_id TEXT NOT NULL,
          total_latency_ms REAL,
          retrieval_latency_ms REAL,
          input_tokens INTEGER,
          output_tokens INTEGER,
          total_tokens INTEGER,
          token_source TEXT,
          hits_json TEXT,
          allow_web_fallback INTEGER NOT NULL DEFAULT 0,
          data_version TEXT,
          retrieval_config_version TEXT,
          projection_version TEXT,
          index_built_at REAL,
          status TEXT NOT NULL DEFAULT 'completed',
          model_provider TEXT,
          model_name TEXT,
          temperature REAL,
          tool_rounds INTEGER,
          compaction_level INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (comparison_id, retrieval_backend)
        );

        CREATE INDEX IF NOT EXISTS retrieval_comparison_created_idx
          ON retrieval_comparison_results (created_at DESC);
        """)
        conn.execute(
            """INSERT INTO app_schema_metadata(component, version)
               VALUES ('chat_runtime', ?)
               ON CONFLICT(component) DO UPDATE SET version = excluded.version""",
            (CHAT_PERSISTENCE_SCHEMA_VERSION,),
        )
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(chat_sessions)").fetchall()
        }
        if "retrieval_backend" not in columns:
            conn.execute(
                "ALTER TABLE chat_sessions "
                "ADD COLUMN retrieval_backend TEXT NOT NULL DEFAULT 'kg'"
            )
        comparison_columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(retrieval_comparison_results)"
            ).fetchall()
        }
        if "status" not in comparison_columns:
            conn.execute(
                "ALTER TABLE retrieval_comparison_results "
                "ADD COLUMN status TEXT NOT NULL DEFAULT 'completed'"
            )
        if "projection_version" not in comparison_columns:
            conn.execute(
                "ALTER TABLE retrieval_comparison_results "
                "ADD COLUMN projection_version TEXT"
            )
        if "index_built_at" not in comparison_columns:
            conn.execute(
                "ALTER TABLE retrieval_comparison_results "
                "ADD COLUMN index_built_at REAL"
            )
        if "owner" not in columns:
            # Sessions created before authentication existed keep an empty owner
            # and therefore stay invisible to every account (fail closed).
            conn.execute(
                "ALTER TABLE chat_sessions ADD COLUMN owner TEXT NOT NULL DEFAULT ''"
            )
        # Rows support the current live demonstration and CSV export only.
        # Comparison results are now persisted across restarts.
        # To clear manually: DELETE FROM retrieval_comparison_results;


def _now() -> str:
    return datetime.now().isoformat()


def _msg_id() -> str:
    return uuid.uuid4().hex[:16]


# ── Session CRUD ──


def upsert_chat_session(
    session_id: str,
    title: Optional[str] = None,
    status: Optional[str] = None,
    recipe_context_json: Optional[str] = None,
    retrieval_backend: Optional[str] = None,
    owner: Optional[str] = None,
) -> dict:
    """插入或更新 chat_sessions 行。"""
    now = _now()
    with _conn() as conn:
        existing = conn.execute(
            "SELECT * FROM chat_sessions WHERE id = ?", (session_id,)
        ).fetchone()

        if existing:
            fields = ["updated_at = ?"]
            params: list[Any] = [now]
            if title is not None:
                fields.append("title = ?")
                params.append(title)
            if status is not None:
                fields.append("status = ?")
                params.append(status)
            if recipe_context_json is not None:
                fields.append("recipe_context_json = ?")
                params.append(recipe_context_json)
            if retrieval_backend is not None:
                fields.append("retrieval_backend = ?")
                params.append(retrieval_backend)
            if owner is not None:
                fields.append("owner = ?")
                params.append(owner)
            params.append(session_id)
            conn.execute(
                f"UPDATE chat_sessions SET {', '.join(fields)} WHERE id = ?",
                params,
            )
        else:
            conn.execute(
                """INSERT INTO chat_sessions
                   (id, title, status, recipe_context_json, retrieval_backend, owner, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session_id,
                    title or "新对话",
                    status or "active",
                    recipe_context_json or "{}",
                    retrieval_backend or "kg",
                    owner or "",
                    now,
                    now,
                ),
            )
    return load_chat_session(session_id) or {}


def load_chat_session(session_id: str) -> Optional[dict]:
    """从 SQLite 完整加载一个 session（含 messages）。"""
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM chat_sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if not row:
            return None

        recipe_context = {}
        raw = row["recipe_context_json"]
        if raw:
            try:
                recipe_context = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                recipe_context = {}

        msg_rows = conn.execute(
            "SELECT * FROM chat_messages WHERE session_id = ? AND deleted_at IS NULL ORDER BY created_at",
            (session_id,),
        ).fetchall()

        messages = []
        for m in msg_rows:
            rag_trace = None
            if m["rag_trace_json"]:
                try:
                    rag_trace = json.loads(m["rag_trace_json"])
                except (json.JSONDecodeError, TypeError):
                    pass
            messages.append({
                "type": "human" if m["role"] == "human" else "ai",
                "content": m["content"],
                "timestamp": m["created_at"],
                "rag_trace": rag_trace,
            })

        return {
            "title": row["title"] or session_id,
            "updated_at": row["updated_at"],
            "messages": messages,
            "recipe_context": recipe_context,
            "retrieval_backend": row["retrieval_backend"],
            "owner": (row["owner"] if "owner" in row.keys() else "") or "",
        }


def session_owner(session_id: str) -> Optional[str]:
    """Return the owning username, or None when the session does not exist."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT owner FROM chat_sessions WHERE id = ?", (session_id,)
        ).fetchone()
    if row is None:
        return None
    return row["owner"] or ""


def list_chat_sessions(
    limit: int = 50,
    retrieval_backend: str | None = None,
    owner: str | None = None,
) -> list[dict]:
    """列出 active session 列表，按 updated_at 倒序。

    传入 owner 时只返回该账号名下的会话；未拥有的历史会话不会被列出。
    """
    with _conn() as conn:
        sql = """SELECT id, title, retrieval_backend, updated_at,
                      (SELECT COUNT(*) FROM chat_messages
                       WHERE session_id = chat_sessions.id AND deleted_at IS NULL) AS msg_count
               FROM chat_sessions
               WHERE status = 'active'
        """
        params: list[Any] = []
        if retrieval_backend:
            sql += " AND retrieval_backend = ?"
            params.append(retrieval_backend)
        if owner is not None:
            sql += " AND owner = ?"
            params.append(owner)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "session_id": row["id"],
                "title": row["title"] or row["id"],
                "message_count": row["msg_count"],
                "updated_at": row["updated_at"],
                "retrieval_backend": row["retrieval_backend"],
            }
            for row in rows
        ]


def archive_chat_session(session_id: str) -> bool:
    """软删除：status='archived'，不再出现在默认列表。"""
    now = _now()
    with _conn() as conn:
        cursor = conn.execute(
            "UPDATE chat_sessions SET status = 'archived', archived_at = ?, updated_at = ? WHERE id = ?",
            (now, now, session_id),
        )
        return cursor.rowcount > 0


def delete_chat_session(session_id: str) -> bool:
    """Permanently delete a session and all session-owned runtime data."""
    with _conn() as conn:
        exists = conn.execute(
            "SELECT 1 FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if exists is None:
            return False
        conn.execute(
            "DELETE FROM retrieval_comparison_results WHERE session_id = ?",
            (session_id,),
        )
        has_cards = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'choice_prompts'"
        ).fetchone()
        if has_cards is not None:
            conn.execute("DELETE FROM choice_prompts WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
        return True


# ── Message CRUD ──


def append_chat_message(
    session_id: str,
    role: str,
    content: str,
    rag_trace: Optional[dict] = None,
) -> dict:
    """向 chat_messages 追加一条消息并更新 session updated_at。"""
    now = _now()
    msg_id = _msg_id()
    with _conn() as conn:
        rag_trace_str = json.dumps(rag_trace, ensure_ascii=False) if rag_trace else None
        conn.execute(
            "INSERT INTO chat_messages (id, session_id, role, content, rag_trace_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (msg_id, session_id, role, content, rag_trace_str, now),
        )
        conn.execute(
            "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
            (now, session_id),
        )
    return {"id": msg_id, "role": role, "content": content, "rag_trace": rag_trace}


def get_persisted_messages(session_id: str) -> list[dict]:
    """获取 session 的持久化消息列表。"""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM chat_messages WHERE session_id = ? AND deleted_at IS NULL ORDER BY created_at",
            (session_id,),
        ).fetchall()
        return [
            {
                "type": "human" if r["role"] == "human" else "ai",
                "content": r["content"],
                "timestamp": r["created_at"],
                "rag_trace": json.loads(r["rag_trace_json"]) if r["rag_trace_json"] else None,
            }
            for r in rows
        ]


def update_session_recipe_context(session_id: str, recipe_context: dict):
    """更新 chat_sessions 的 recipe_context_json 快照。"""
    now = _now()
    raw = json.dumps(recipe_context, ensure_ascii=False)
    with _conn() as conn:
        conn.execute(
            "UPDATE chat_sessions SET recipe_context_json = ?, updated_at = ? WHERE id = ?",
            (raw, now, session_id),
        )


COMPARISON_CSV_COLUMNS = [
    "comparison_id",
    "问题",
    "question",
    "KG答案",
    "KG总耗时(ms)",
    "KG检索耗时(ms)",
    "KG输入Token",
    "KG输出Token",
    "KG总Token",
    "KG Token来源",
    "KG命中证据",
    "KG数据版本",
    "KG投影版本",
    "KG工具轮次",
    "KG压缩级别",
    "Excel答案",
    "Excel总耗时(ms)",
    "Excel检索耗时(ms)",
    "Excel输入Token",
    "Excel输出Token",
    "Excel总Token",
    "Excel Token来源",
    "Excel命中证据",
    "Excel数据版本",
    "Excel索引构建时间",
    "Excel工具轮次",
    "Excel压缩级别",
    "模型提供方",
    "模型",
    "温度",
    "检索配置版本",
    "联网搜索",
    "创建时间",
]


def upsert_comparison_result(
    *,
    comparison_id: str,
    retrieval_backend: str,
    question: str,
    answer: str,
    session_id: str,
    total_latency_ms: float | None,
    retrieval_latency_ms: float | None,
    input_tokens: int | None,
    output_tokens: int | None,
    total_tokens: int | None,
    token_source: str | None,
    hits: list[dict] | None,
    allow_web_fallback: bool,
    data_version: str | None,
    retrieval_config_version: str | None,
    projection_version: str | None = None,
    index_built_at: float | None = None,
    status: str = "completed",
    model_provider: str | None = None,
    model_name: str | None = None,
    temperature: float | None = None,
    tool_rounds: int | None = None,
    compaction_level: int = 0,
) -> dict:
    """Insert or replace one side of a KG/Excel comparison."""
    if retrieval_backend not in {"kg", "excel_hybrid"}:
        raise ValueError("retrieval_backend must be kg or excel_hybrid")
    now = _now()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO retrieval_comparison_results (
                 comparison_id, retrieval_backend, question, answer, session_id,
                 total_latency_ms, retrieval_latency_ms, input_tokens,
                 output_tokens, total_tokens, token_source, hits_json,
                 allow_web_fallback, data_version, retrieval_config_version,
                 projection_version, index_built_at, status, model_provider,
                 model_name, temperature, tool_rounds, compaction_level,
                 created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(comparison_id, retrieval_backend) DO UPDATE SET
                 question=excluded.question,
                 answer=excluded.answer,
                 session_id=excluded.session_id,
                 total_latency_ms=excluded.total_latency_ms,
                 retrieval_latency_ms=excluded.retrieval_latency_ms,
                 input_tokens=excluded.input_tokens,
                 output_tokens=excluded.output_tokens,
                 total_tokens=excluded.total_tokens,
                 token_source=excluded.token_source,
                 hits_json=excluded.hits_json,
                 allow_web_fallback=excluded.allow_web_fallback,
                 data_version=excluded.data_version,
                 retrieval_config_version=excluded.retrieval_config_version,
                 projection_version=excluded.projection_version,
                 index_built_at=excluded.index_built_at,
                 status=excluded.status,
                 model_provider=excluded.model_provider,
                 model_name=excluded.model_name,
                 temperature=excluded.temperature,
                 tool_rounds=excluded.tool_rounds,
                 compaction_level=excluded.compaction_level,
                 updated_at=excluded.updated_at""",
            (
                comparison_id,
                retrieval_backend,
                question,
                answer,
                session_id,
                total_latency_ms,
                retrieval_latency_ms,
                input_tokens,
                output_tokens,
                total_tokens,
                token_source,
                json.dumps(hits or [], ensure_ascii=False),
                int(allow_web_fallback),
                data_version,
                retrieval_config_version,
                projection_version,
                index_built_at,
                status,
                model_provider,
                model_name,
                temperature,
                tool_rounds,
                compaction_level,
                now,
                now,
            ),
        )
    return {"comparison_id": comparison_id, "retrieval_backend": retrieval_backend}


def _comparison_scope(
    comparison_ids: list[str] | None,
    owner: str | None,
) -> tuple[str, list[Any]]:
    """Build the shared WHERE clause for listing, exporting and deleting rows."""
    clauses: list[str] = []
    params: list[Any] = []
    if comparison_ids:
        placeholders = ",".join("?" for _ in comparison_ids)
        clauses.append(f"retrieval_comparison_results.comparison_id IN ({placeholders})")
        params.extend(comparison_ids)
    if owner is not None:
        clauses.append("chat_sessions.owner = ?")
        params.append(owner)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params


def list_comparison_rows(
    comparison_ids: list[str] | None = None,
    owner: str | None = None,
) -> list[dict]:
    """Return normalized rows for history and export."""
    with _conn() as conn:
        where, params = _comparison_scope(comparison_ids, owner)
        joins = (
            " JOIN chat_sessions ON chat_sessions.id = retrieval_comparison_results.session_id"
            if owner is not None
            else ""
        )
        sql = (
            "SELECT retrieval_comparison_results.* FROM retrieval_comparison_results"
            f"{joins}{where}"
            " ORDER BY retrieval_comparison_results.created_at DESC,"
            " retrieval_comparison_results.comparison_id,"
            " retrieval_comparison_results.retrieval_backend"
        )
        rows = conn.execute(sql, params).fetchall()
    result: list[dict] = []
    for row in rows:
        item = dict(row)
        try:
            item["hits"] = json.loads(item.pop("hits_json") or "[]")
        except (json.JSONDecodeError, TypeError):
            item["hits"] = []
            item.pop("hits_json", None)
        item["allow_web_fallback"] = bool(item["allow_web_fallback"])
        result.append(item)
    return result


def delete_comparisons(comparison_ids: list[str], owner: str | None = None) -> int:
    if not comparison_ids:
        return 0
    with _conn() as conn:
        where, params = _comparison_scope(comparison_ids, owner)
        if owner is None:
            sql = f"DELETE FROM retrieval_comparison_results{where}"
        else:
            # SQLite has no JOIN clause on DELETE, so select the target rowids first.
            joins = (
                " JOIN chat_sessions"
                " ON chat_sessions.id = retrieval_comparison_results.session_id"
            )
            sql = (
                "DELETE FROM retrieval_comparison_results WHERE rowid IN ("
                "SELECT retrieval_comparison_results.rowid"
                f" FROM retrieval_comparison_results{joins}{where})"
            )
        cursor = conn.execute(sql, params)
        return cursor.rowcount


def _csv_value(value: Any) -> str:
    return "" if value is None else str(value)


def export_comparison_csv(
    comparison_ids: list[str] | None = None,
    owner: str | None = None,
) -> bytes:
    """Pivot normalized comparison rows into one UTF-8-BOM row per question."""
    grouped: dict[str, dict[str, dict]] = {}
    for item in list_comparison_rows(comparison_ids, owner=owner):
        grouped.setdefault(item["comparison_id"], {})[
            item["retrieval_backend"]
        ] = item

    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=COMPARISON_CSV_COLUMNS)
    writer.writeheader()
    for comparison_id, sides in grouped.items():
        kg = sides.get("kg", {})
        excel = sides.get("excel_hybrid", {})
        first = kg or excel
        hits = lambda side: json.dumps(side.get("hits") or [], ensure_ascii=False)
        writer.writerow(
            {
                "comparison_id": comparison_id,
                "问题": first.get("question", ""),
                "question": first.get("question", ""),
                "KG答案": kg.get("answer", ""),
                "KG总耗时(ms)": _csv_value(kg.get("total_latency_ms")),
                "KG检索耗时(ms)": _csv_value(kg.get("retrieval_latency_ms")),
                "KG输入Token": _csv_value(kg.get("input_tokens")),
                "KG输出Token": _csv_value(kg.get("output_tokens")),
                "KG总Token": _csv_value(kg.get("total_tokens")),
                "KG Token来源": kg.get("token_source", ""),
                "KG命中证据": hits(kg),
                "KG数据版本": kg.get("data_version", ""),
                "KG投影版本": kg.get("projection_version", ""),
                "KG工具轮次": _csv_value(kg.get("tool_rounds")),
                "KG压缩级别": _csv_value(kg.get("compaction_level")),
                "Excel答案": excel.get("answer", ""),
                "Excel总耗时(ms)": _csv_value(excel.get("total_latency_ms")),
                "Excel检索耗时(ms)": _csv_value(
                    excel.get("retrieval_latency_ms")
                ),
                "Excel输入Token": _csv_value(excel.get("input_tokens")),
                "Excel输出Token": _csv_value(excel.get("output_tokens")),
                "Excel总Token": _csv_value(excel.get("total_tokens")),
                "Excel Token来源": excel.get("token_source", ""),
                "Excel命中证据": hits(excel),
                "Excel数据版本": excel.get("data_version", ""),
                "Excel索引构建时间": _csv_value(
                    excel.get("index_built_at")
                ),
                "Excel工具轮次": _csv_value(excel.get("tool_rounds")),
                "Excel压缩级别": _csv_value(excel.get("compaction_level")),
                "模型提供方": first.get("model_provider", ""),
                "模型": first.get("model_name", ""),
                "温度": _csv_value(first.get("temperature")),
                "检索配置版本": first.get("retrieval_config_version", ""),
                "联网搜索": "是" if first.get("allow_web_fallback") else "否",
                "创建时间": first.get("created_at", ""),
            }
        )
    return ("\ufeff" + stream.getvalue()).encode("utf-8")
