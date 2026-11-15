"""Relation-vector query integration."""

from __future__ import annotations

import os
from typing import Any

from backend.recipe_relation_vector_retriever import search_relation_vectors
from backend.tool_result import make_tool_result


def _query_type(mode: str, intent: str) -> str:
    if intent == "graph_meta_query":
        return "graph_meta"
    if intent == "dish_existence_query":
        return "dish_existence"
    if intent == "dish_detail_query":
        return "dish_detail"
    if intent in {"ingredient_combo_query", "scenario_recommendation_query"}:
        return "recommendation"
    return mode or "recipe_query"


def _relation_field_for_plan(plan: dict) -> list[str]:
    field = str(plan.get("field") or plan.get("attribute") or "").strip()
    return {
        "fire": ["fire_control_process"],
        "prep": ["prep_process"],
        "cooking_process": ["cooking_process"],
        "method": ["cooking_method_desc", "cooking_process"],
        "tips": ["cooking_tips"],
    }.get(field, [])


def _relation_vector_result(plan: dict, system: Any) -> dict | None:
    """按 plan.field 检索关系文本，不在向量层自行判断用户意图。"""
    fields = _relation_field_for_plan(plan)
    dish = str(plan.get("dish") or "").strip()
    if not fields or not dish:
        return None
    try:
        matches = search_relation_vectors(
            str(plan.get("source_text") or dish),
            system,
            dish_names=[dish],
            fields=fields,
            top_k=int(os.getenv("RECIPE_RELATION_VECTOR_TOP_K", "3")),
        )
    except Exception:
        return None
    if not matches:
        return None
    data = {
        "dish": dish,
        "field": str(plan.get("field") or plan.get("attribute") or ""),
        "matches": [
            {
                "dish_name": item.dish_name,
                "field": item.field,
                "field_label": item.field_label,
                "text": item.text,
                "score": item.score,
            }
            for item in matches
        ],
    }
    content = matches[0].text.strip()
    return make_tool_result(
        tool="recipe_query_tool",
        query_type="relation_vector",
        ok=True,
        source="local_kg_relation_vector",
        data=data,
        message=f"根据本地菜谱图谱，{dish}的{matches[0].field_label}如下：\n{content}",
        meta={"match_mode": "vector", "score": matches[0].score},
    )
