"""Recommendation-vector execution for structured recipe plans."""

from __future__ import annotations

from backend.recipe_recommendation_vector_retriever import (
    RecommendationIndexMissingError,
    format_recommendation_answer,
    recommendation_query_from_plan,
    retrieve_recommendations,
)
from backend.tool_result import make_tool_result


def _execute_v2_recommendation(plan: dict) -> dict | None:
    source_text = str(plan.get("source_text") or "").strip()
    ranking_mode = str(plan.get("ranking_mode") or "hybrid")
    if not source_text:
        return None
    try:
        parsed = recommendation_query_from_plan(plan)
        if parsed.needs_clarification:
            return make_tool_result(
                tool="recipe_query_tool",
                query_type="recommendation",
                ok=False,
                source="local_kg",
                message=format_recommendation_answer(parsed, []),
                meta={"match_mode": "needs_clarification"},
            )
        candidates = retrieve_recommendations(
            parsed,
            top_k=int(plan.get("limit") or 5),
            ranking_mode=ranking_mode,
        )
    except (RecommendationIndexMissingError, FileNotFoundError, ModuleNotFoundError):
        return None
    if not candidates:
        if plan.get("ranking_mode"):
            return make_tool_result(
                tool="recipe_query_tool",
                query_type="recommendation",
                ok=False,
                source="local_kg",
                data={"candidates": []},
                message=format_recommendation_answer(parsed, []),
                meta={"match_mode": f"ablation_{ranking_mode}"},
            )
        return None
    return make_tool_result(
        tool="recipe_query_tool",
        query_type="recommendation",
        ok=True,
        source="local_kg",
        data={
            "candidates": [
                {
                    "dish_name": item.dish_name,
                    "score": item.score,
                    "graph_reasons": list(item.graph_reasons),
                    "vector_score": item.vector_score,
                    "matched_core_ingredients": list(item.matched_core_ingredients),
                }
                for item in candidates
            ],
        },
        message=format_recommendation_answer(parsed, candidates),
        meta={"match_mode": "hybrid_rrf" if ranking_mode == "hybrid" else f"ablation_{ranking_mode}"},
    )
