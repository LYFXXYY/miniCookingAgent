"""Structured plan adapter for recipe graph and vector retrieval."""

from __future__ import annotations

from backend.tool_result import error_result, make_tool_result

from .catalog import _get_recipe_v2_system, _normalize_v2_field
from .formatters import (
    _format_cooking_process_result,
    _format_full_recipe_result,
    _format_ingredients_result,
    _reliable_cooking_tips,
)
from .recommendation import _execute_v2_recommendation
from .relations import _query_type, _relation_vector_result
from .handlers import resolve_query_handler


def query_recipe_plan(plan: dict, kg_path: str | None = None) -> dict:
    """执行结构化 plan，返回统一 JSON 兼容结果。"""
    if not isinstance(plan, dict):
        return error_result(
            tool="recipe_query_tool",
            query_type="invalid_plan",
            code="PLAN_NOT_OBJECT",
            message="菜谱查询参数无效：plan 必须是对象。",
            detail=f"收到 {type(plan).__name__}",
            source="local_kg",
        )

    mode = str(plan.get("mode") or "dish")
    intent = str(plan.get("intent") or "dish_detail_query")
    try:
        system = _get_recipe_v2_system(kg_path)
    except FileNotFoundError as exc:
        return error_result(
            tool="recipe_query_tool",
            query_type="system_error",
            code="KG_NOT_FOUND",
            message="本地菜谱知识图谱文件不存在。",
            detail=str(exc),
            source="local_kg",
        )
    except Exception as exc:
        return error_result(
            tool="recipe_query_tool",
            query_type="system_error",
            code="KG_LOAD_FAILED",
            message="本地菜谱知识图谱加载失败。",
            detail=f"{type(exc).__name__}: {exc}",
            source="local_kg",
        )

    if (
        intent in {"ingredient_combo_query", "scenario_recommendation_query"}
        and not bool(plan.get("randomize"))
        and not (intent == "ingredient_combo_query" and len(plan.get("ingredients") or []) > 1)
        and not (plan.get("dish_category") == "cold_dish" and plan.get("evidence_policy") == "strict")
    ):
        recommendation = _execute_v2_recommendation(plan)
        if recommendation is not None:
            return recommendation

    normalized_field = _normalize_v2_field(plan.get("field"), plan.get("attribute"))
    try:
        handler = resolve_query_handler(mode, intent)
        if handler is None:
            return error_result(
                tool="recipe_query_tool", query_type="invalid_plan", code="UNSUPPORTED_INTENT",
                message=f"暂不支持查询意图：{intent}", source="local_kg",
            )
        result = handler.execute(plan, system)
        # Handlers may terminate with a fully formed ToolResult (for example
        # graph metadata, existence checks, or a candidate confirmation).
        # Do not wrap it again as if it were a raw QueryExecutor payload.
        if isinstance(result, dict) and result.get("tool") == "recipe_query_tool" and result.get("schema_version"):
            return result
    except Exception as exc:
        return error_result(
            tool="recipe_query_tool",
            query_type="execution_error",
            code="QUERY_EXECUTION_FAILED",
            message="本地菜谱查询执行失败。",
            detail=f"{type(exc).__name__}: {exc}",
            source="local_kg",
        )

    if not isinstance(result, dict):
        return error_result(
            tool="recipe_query_tool",
            query_type="invalid_result",
            code="RESULT_NOT_OBJECT",
            message="本地菜谱查询返回了无效结果。",
            detail=f"返回类型：{type(result).__name__}",
            source="local_kg",
        )

    success = bool(result.get("success"))
    if (
        not success
        and plan.get("dish_category") == "cold_dish"
        and plan.get("evidence_policy") == "strict"
    ):
        original = str(plan.get("source_text") or "凉菜推荐").strip()
        choice_prompt = {
            "id": f"cold_dish_broaden_{abs(hash(original))}",
            "type": "strict_cold_dish_broadening",
            "question": "本地图谱没有找到带有明确凉菜证据的结果，要扩大检索范围吗？",
            "options": [
                {"key": "A", "label": "扩大到凉拌、腌制、冷食", "send_text": "扩大到凉拌、腌制、冷食"},
                {"key": "B", "label": "重新描述需求", "send_text": "重新描述需求"},
            ],
            "pending_type": "strict_cold_dish_broadening",
            "pending_payload": {"original_query": original},
        }
        return make_tool_result(
            tool="recipe_query_tool",
            query_type="recommendation",
            ok=True,
            source="local_kg",
            data=result,
            message="本地图谱没有找到带有明确凉菜证据的结果。你可以选择扩大到凉拌、腌制、冷食，或重新描述需求。",
            meta={"strict_no_match": True, "choice_prompt": choice_prompt, "plan": plan},
        )
    if not success and mode == "dish":
        vector_result = _relation_vector_result(plan, system)
        if vector_result is not None:
            return vector_result

    message = str(result.get("human_readable") or "").strip()
    if success and mode == "dish" and bool(plan.get("show_all")):
        message = _format_full_recipe_result(result)
    elif success and mode == "dish" and plan.get("field") in {"ingredients", "seasonings", "ingredients_and_seasonings"}:
        message = _format_ingredients_result(result, seasonings_only=plan.get("field") == "seasonings")
    elif success and mode == "dish" and normalized_field == "cooking_process":
        message = _format_cooking_process_result(result, post_pot_only=bool(plan.get("post_pot_only")))
    elif success and mode == "dish" and normalized_field == "cooking_tips":
        if _reliable_cooking_tips(result.get("value")):
            message = f"根据本地菜谱图谱，{result.get('dish_name') or '这道菜'}的注意事项如下：\n\n{result.get('value')}"
        else:
            message = f"根据本地菜谱图谱，{result.get('dish_name') or '这道菜'}暂无可靠的注意事项记录。"
    if not message:
        message = "本地菜谱查询完成。" if success else "本地图谱没有找到符合条件的结果。"
    query_type = _query_type(mode, intent)
    return make_tool_result(
        tool="recipe_query_tool",
        query_type=query_type,
        ok=success,
        source="local_kg",
        data=result,
        message=message,
        web_fallback_allowed=(not success and intent in {"dish_detail_query", "dish_existence_query"}),
        meta={
            "match_mode": "fuzzy" if result.get("is_fuzzy") else ("exact" if success else "none"),
            "count": result.get("count"),
            "plan": plan,
        },
    )
