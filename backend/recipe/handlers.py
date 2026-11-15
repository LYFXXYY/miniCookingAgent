"""Declarative execution handlers for compiled recipe QueryPlans."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.tool_result import error_result, make_tool_result

from .catalog import _dish_alias_candidates, _normalize_v2_field
from .formatters import _has_field_value
from .relations import _query_type


@dataclass(frozen=True)
class QueryHandler:
    name: str
    required_fields: tuple[str, ...] = ()
    supported_target_kinds: tuple[str, ...] = ()

    def matches(self, mode: str, intent: str) -> bool:
        return False

    def execute(self, plan: dict, system: Any) -> dict:
        raise NotImplementedError


class GraphMetaHandler(QueryHandler):
    def matches(self, mode: str, intent: str) -> bool:
        return intent == "graph_meta_query"

    def execute(self, plan: dict, system: Any) -> dict:
        count = len(getattr(system.executor, "dish_nodes", {}) or {})
        return make_tool_result(
            tool="recipe_query_tool", query_type="graph_meta", ok=True, source="local_kg",
            data={"dish_count": count}, message=f"本地菜谱知识图谱当前收录 {count} 道菜。",
            meta={"match_mode": "exact"},
        )


class ComboHandler(QueryHandler):
    def matches(self, mode: str, intent: str) -> bool:
        return mode == "combo" or intent in {"ingredient_combo_query", "reverse_entity_query", "scenario_recommendation_query"}

    def execute(self, plan: dict, system: Any) -> dict:
        return system.query_combo(
            ingredients=plan.get("ingredients"), technique=plan.get("technique"),
            taste=plan.get("taste"), cuisine=plan.get("cuisine"), exclude=plan.get("exclude"),
            limit=plan.get("limit", 20), randomize=bool(plan.get("randomize")),
            main_ingredient_only=bool(plan.get("main_ingredient_only")),
            dish_category=plan.get("dish_category"),
        )


class ReverseEntityHandler(ComboHandler):
    """Graph-first reverse traversal for ingredient/technique/etc. targets."""

    def matches(self, mode: str, intent: str) -> bool:
        return intent == "reverse_entity_query"


class MissingIngredientsHandler(QueryHandler):
    def matches(self, mode: str, intent: str) -> bool:
        return mode == "missing" or intent == "missing_ingredients_query"

    def execute(self, plan: dict, system: Any) -> dict:
        dish = str(plan.get("dish") or "").strip()
        ingredients = plan.get("ingredients") or []
        if not dish or not ingredients:
            return error_result(
                tool="recipe_query_tool", query_type="invalid_plan", code="MISSING_FIELDS",
                message="缺失食材查询需要菜名和已有食材。", source="local_kg",
            )
        return system.query_missing(dish_name=dish, ingredients=ingredients)


class DishHandler(QueryHandler):
    def matches(self, mode: str, intent: str) -> bool:
        return mode == "dish" or intent in {"dish_detail_query", "dish_existence_query"}

    @staticmethod
    def _requires_confirmation(dish: str, *, query_type: str = "dish_resolution") -> dict:
        return make_tool_result(
            tool="recipe_query_tool", query_type=query_type, ok=False, source="local_kg",
            data={"dish": dish, "requires_confirmation": True},
            message=f"未确认菜名「{dish}」，请先从候选卡片中选择。",
            web_fallback_allowed=True, meta={"match_mode": "requires_confirmation"},
        )

    def execute(self, plan: dict, system: Any) -> dict:
        intent = str(plan.get("intent") or "dish_detail_query")
        dish = str(plan.get("dish") or "").strip()
        if not dish:
            return error_result(
                tool="recipe_query_tool", query_type="invalid_plan", code="DISH_REQUIRED",
                message="菜谱查询需要明确的菜名。", source="local_kg",
            )
        selected_id = str(plan.get("dish_id") or "").strip()
        dish_nodes = getattr(system.executor, "dish_nodes", {}) or {}
        if selected_id:
            valid_ids = {str(node_id) for node_id in dish_nodes.values()}
            if selected_id not in valid_ids:
                return error_result(
                    tool="recipe_query_tool", query_type="dish_resolution", code="INVALID_CANDIDATE_ID",
                    message="候选菜谱已失效，请重新选择。", source="local_kg",
                )
            selected_node = system.graph.nodes[selected_id]
            dish = str(selected_node.get("name") or "").strip()
            if not dish:
                return error_result(
                    tool="recipe_query_tool", query_type="dish_resolution", code="CANDIDATE_NAME_MISSING",
                    message="候选菜谱信息不完整，请重新选择。", source="local_kg",
                )
        elif dish not in dish_nodes:
            resolution = plan.get("resolution") if isinstance(plan.get("resolution"), dict) else {}
            dish_resolution = resolution.get("dish") if isinstance(resolution.get("dish"), dict) else {}
            resolution_mode = str(resolution.get("match_mode") or dish_resolution.get("match_mode") or "")
            if resolution_mode == "explicit_unknown":
                return make_tool_result(
                    tool="recipe_query_tool",
                    query_type=_query_type(str(plan.get("mode") or "dish"), intent),
                    ok=False,
                    source="local_kg",
                    data={"dish": dish, "candidates": []},
                    message=f"本地图谱暂时没有收录「{dish}」。",
                    web_fallback_allowed=True,
                    meta={"match_mode": "explicit_unknown"},
                )
            return self._requires_confirmation(dish, query_type=_query_type(str(plan.get("mode") or "dish"), intent))

        if intent == "dish_existence_query":
            dish_id = selected_id or None
            matched = dish
            score = 1.0 if selected_id else 0.0
            if not dish_id:
                dish_id, matched, score = system.executor.find_dish(dish)
            if not dish_id:
                return make_tool_result(
                    tool="recipe_query_tool", query_type="dish_existence", ok=False, source="local_kg",
                    data={"dish": dish, "candidates": plan.get("dish_candidates", [])},
                    message=f"本地图谱暂时没有收录「{dish}」。", web_fallback_allowed=True,
                    meta={"match_mode": "none"},
                )
            return make_tool_result(
                tool="recipe_query_tool", query_type="dish_existence", ok=True, source="local_kg",
                data={"dish": matched, "score": score}, message=f"本地菜谱图谱有收录「{matched}」。",
                meta={"match_mode": "exact" if score >= 1.0 else "fuzzy", "confidence": score},
            )

        normalized_field = _normalize_v2_field(plan.get("field"), plan.get("attribute"))
        if not selected_id:
            resolution = plan.get("resolution") if isinstance(plan.get("resolution"), dict) else {}
            dish_resolution = resolution.get("dish") if isinstance(resolution.get("dish"), dict) else {}
            resolution_mode = str(resolution.get("match_mode") or dish_resolution.get("match_mode") or "")
            if resolution_mode in {"fuzzy", "normalized", "family"}:
                return self._requires_confirmation(dish)
        result = system.query_dish(
            dish_name=dish, field=normalized_field,
            show_ingredients=bool(plan.get("show_ingredients") or plan.get("show_all")),
            show_techniques=bool(plan.get("show_techniques") or plan.get("show_all")),
            show_seasonings=bool(plan.get("show_seasonings") or plan.get("show_all")),
            show_all=bool(plan.get("show_all")),
        )
        if result.get("success") and normalized_field and not _has_field_value(result, normalized_field):
            for candidate in _dish_alias_candidates(dish)[1:]:
                alternate = system.query_dish(candidate, field=normalized_field)
                if alternate.get("success") and _has_field_value(alternate, normalized_field):
                    alternate["alias_resolution"] = {
                        "requested_dish": dish, "matched_dish": alternate.get("dish_name"),
                        "reason": "requested node lacks requested field",
                    }
                    result = alternate
                    break
        if result.get("success") and normalized_field and not _has_field_value(result, normalized_field):
            compatible_fields = {
                "cooking_process": ("cooking_method_desc", "fire_control_process"),
                "cooking_method_desc": ("cooking_process",),
            }
            for compatible_field in compatible_fields.get(normalized_field, ()):
                alternate = system.query_dish(dish, field=compatible_field)
                if alternate.get("success") and _has_field_value(alternate, compatible_field):
                    alternate["field_fallback"] = {
                        "requested_field": normalized_field,
                        "matched_field": compatible_field,
                        "reason": "requested graph field is empty; used compatible recipe evidence",
                    }
                    result = alternate
                    break
        return result


QUERY_HANDLERS: tuple[QueryHandler, ...] = (
    GraphMetaHandler("graph_meta_query"),
    ReverseEntityHandler("reverse_entity_query", supported_target_kinds=("ingredient", "technique", "taste", "cuisine")),
    ComboHandler("ingredient_combo_query", supported_target_kinds=("ingredient", "technique", "taste", "cuisine")),
    MissingIngredientsHandler("missing_ingredients_query", required_fields=("dish", "ingredients")),
    DishHandler("dish_detail_query", required_fields=("dish",), supported_target_kinds=("dish",)),
)


def resolve_query_handler(mode: str, intent: str) -> QueryHandler | None:
    return next((handler for handler in QUERY_HANDLERS if handler.matches(mode, intent)), None)
