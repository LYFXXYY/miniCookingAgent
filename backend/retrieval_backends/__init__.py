"""Stable recipe-retrieval backend dispatcher."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.recipe import kg_dish_names, kg_entity_names
from backend.recipe.adapter import query_recipe_plan as query_kg_recipe_plan
from backend.retrieval_context import current_retrieval_backend
from backend.tool_result import error_result

from .evidence_projector import project_recipe_evidence, render_projected_recipe_answer


DEFAULT_RETRIEVAL_BACKEND = "kg"


def _selected_backend(backend: str | None) -> str:
    return str(
        backend
        or current_retrieval_backend(
            os.getenv("MINICOOK_RETRIEVAL_BACKEND") or DEFAULT_RETRIEVAL_BACKEND
        )
    ).strip().lower()


def execute_recipe_plan(
    plan: dict[str, Any],
    *,
    backend: str | None = None,
    index_dir: Path | str | None = None,
    random_seed: int | None = None,
) -> dict[str, Any]:
    """Execute one QueryPlan through the selected retrieval backend."""
    selected = _selected_backend(backend)
    if selected == "excel_hybrid":
        from backend.excel_rag import query_excel_recipe_plan

        try:
            result = query_excel_recipe_plan(
                plan,
                index_dir=index_dir,
                random_seed=random_seed,
            )
            return project_recipe_evidence(result, plan=plan, backend="excel_hybrid")
        except FileNotFoundError as exc:
            result = error_result(
                tool="recipe_query_tool",
                query_type="index_status",
                code="INDEX_NOT_BUILT",
                message="Excel 菜谱索引尚未构建，请先运行 scripts/build_excel_rag_index.py。",
                detail=str(exc),
                source="excel_rag",
                web_fallback_allowed=False,
            )
            return project_recipe_evidence(result, plan=plan, backend="excel_hybrid")
    if selected != "kg":
        raise ValueError(f"unsupported retrieval backend: {selected}; expected kg or excel_hybrid")

    result = query_kg_recipe_plan(plan)
    if not isinstance(result, dict):
        return result
    meta = dict(result.get("meta") or {})
    meta["retrieval_backend"] = "kg"
    return project_recipe_evidence({**result, "meta": meta}, plan=plan, backend="kg")


def recipe_dish_names(
    *, backend: str | None = None, index_dir: Path | str | None = None
) -> set[str]:
    """Return the selected backend's canonical dish catalog for routing."""
    if _selected_backend(backend) == "kg":
        return kg_dish_names()
    from backend.excel_rag.index_store import resolve_index_dir

    try:
        dishes, _ = _excel_catalog(str(resolve_index_dir(index_dir)))
    except FileNotFoundError:
        return set()
    return set(dishes)


def _terms(value: str) -> set[str]:
    terms: set[str] = set()
    for raw in re.split(r"[、,，;；|/\s]+", str(value or "")):
        cleaned = re.sub(r"\d+(?:\.\d+)?\s*(?:克|千克|公斤|斤|两|个|只|条|勺|毫升|ml)?$", "", raw).strip()
        if cleaned:
            terms.add(cleaned)
    return terms


def recipe_entity_names(
    *, backend: str | None = None, index_dir: Path | str | None = None
) -> dict[str, set[str]]:
    """Return entity lexicons without exposing backend-specific storage to routing."""
    if _selected_backend(backend) == "kg":
        return kg_entity_names()
    from backend.excel_rag.index_store import resolve_index_dir

    try:
        _, frozen_entities = _excel_catalog(str(resolve_index_dir(index_dir)))
    except FileNotFoundError:
        return {"Dish": set(), "Ingredient": set(), "Technique": set(), "Taste": set(), "Cuisine": set()}
    return {key: set(values) for key, values in frozen_entities}


@lru_cache(maxsize=4)
def _excel_catalog(index_dir: str) -> tuple[frozenset[str], tuple[tuple[str, frozenset[str]], ...]]:
    from backend.excel_rag.index_store import load_index_records

    records = load_index_records(index_dir)
    entities: dict[str, set[str]] = {
        "Dish": set(), "Ingredient": set(), "Technique": set(), "Taste": set(), "Cuisine": set()
    }
    for item in records:
        entities["Dish"].add(item.dish_name)
        entities["Ingredient"].update(_terms(f"{item.main_ingredients};{item.auxiliary_ingredients}"))
        entities["Technique"].update(_terms(item.technique))
        entities["Taste"].update(_terms(item.taste))
        entities["Cuisine"].update(_terms(item.cuisine))
    return frozenset(entities["Dish"]), tuple((key, frozenset(values)) for key, values in entities.items())


def clear_catalog_cache() -> None:
    _excel_catalog.cache_clear()


__all__ = [
    "DEFAULT_RETRIEVAL_BACKEND", "execute_recipe_plan", "recipe_dish_names", "recipe_entity_names",
    "clear_catalog_cache",
    "project_recipe_evidence", "render_projected_recipe_answer",
]
