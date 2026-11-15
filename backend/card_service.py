"""Persistent, session-owned recipe choice cards."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now().isoformat()


class CardStore:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.db_path))
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS choice_prompts (
                  id TEXT PRIMARY KEY,
                  session_id TEXT NOT NULL,
                  retrieval_backend TEXT NOT NULL,
                  question TEXT NOT NULL,
                  options_json TEXT NOT NULL,
                  consumed_candidate_id TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS choice_prompts_session_idx
                  ON choice_prompts(session_id, created_at DESC);
                """
            )

    @staticmethod
    def _candidate_id(backend: str, candidate: dict[str, Any]) -> str:
        identity = str(
            candidate.get("candidate_id")
            or candidate.get("source_id")
            or candidate.get("cook_id")
            or candidate.get("recipe_id")
            or candidate.get("dish_name")
            or candidate.get("name")
            or ""
        ).strip()
        if not identity:
            raise ValueError("candidate requires a stable id or dish name")
        digest = hashlib.sha1(f"{backend}|{identity}".encode("utf-8")).hexdigest()[:16]
        return f"dish_{digest}"

    def create_prompt(
        self,
        *,
        session_id: str,
        backend: str,
        question: str,
        candidates: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if backend not in {"kg", "excel_hybrid"}:
            raise ValueError("unsupported retrieval backend")
        options: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, raw in enumerate(candidates):
            candidate = dict(raw)
            dish_name = str(candidate.get("dish_name") or candidate.get("name") or "").strip()
            if not dish_name:
                continue
            candidate_id = self._candidate_id(backend, candidate)
            if candidate_id in seen:
                continue
            seen.add(candidate_id)
            candidate["candidate_id"] = candidate_id
            candidate["dish_name"] = dish_name
            options.append(
                {
                    "key": chr(ord("A") + index) if index < 26 else str(index + 1),
                    "label": dish_name,
                    "candidate_id": candidate_id,
                    **candidate,
                }
            )
        if not options:
            raise ValueError("choice prompt requires at least one candidate")

        prompt_id = f"choice_{uuid.uuid4().hex}"
        now = _now()
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO choice_prompts
                   (id, session_id, retrieval_backend, question, options_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    prompt_id,
                    session_id,
                    backend,
                    question,
                    json.dumps(options, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return {
            "id": prompt_id,
            "type": "recipe_candidates",
            "question": question,
            "options": options,
            "backend": backend,
            "consumed": False,
        }

    def consume(
        self,
        *,
        prompt_id: str,
        candidate_id: str,
        session_id: str,
        backend: str,
    ) -> dict[str, Any]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM choice_prompts WHERE id = ?",
                (prompt_id,),
            ).fetchone()
            if row is None:
                raise ValueError("choice prompt not found")
            if row["session_id"] != session_id or row["retrieval_backend"] != backend:
                raise ValueError("choice prompt does not belong to this session and backend")
            if row["consumed_candidate_id"]:
                raise ValueError("choice prompt already consumed")
            options = json.loads(row["options_json"])
            selected = next(
                (item for item in options if item.get("candidate_id") == candidate_id),
                None,
            )
            if selected is None:
                raise ValueError("candidate does not belong to this choice prompt")
            connection.execute(
                """UPDATE choice_prompts
                   SET consumed_candidate_id = ?, updated_at = ?
                   WHERE id = ? AND consumed_candidate_id IS NULL""",
                (candidate_id, _now(), prompt_id),
            )
            connection.commit()
            return selected
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


__all__ = ["CardStore"]
