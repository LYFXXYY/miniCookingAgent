"""Stable semantic tools exposed to the network-model agent."""

from __future__ import annotations

import asyncio
from typing import Any

from backend.agent_runtime import ToolDefinition
from backend.agent_tools import recipe_query_tool, web_search_tool
from backend.retrieval_context import is_web_fallback_enabled


# P0-2: 清理冗余字段，只保留规范名（后端实际存储的字段）
# 别名通过 FIELD_ALIASES 映射到规范名，确保向后兼容
RECIPE_FIELDS = [
    "full_recipe",
    "cooking_method_desc",  # 规范名（原 method/cooking_method 映射到此）
    "prep_process",         # 规范名（原 prep 映射到此）
    "cooking_process",      # 规范名
    "fire_control_process", # 规范名（原 fire 映射到此）
    "cooking_tips",         # 规范名（原 tips 映射到此）
    "ingredients",
    "seasonings",
    "techniques",
    "existence",
    "count",
]

# 别名字段映射表：模型可能选旧字段名，自动路由到规范名
FIELD_ALIASES = {
    "method": "cooking_method_desc",
    "cooking_method": "cooking_method_desc",
    "prep": "prep_process",
    "fire": "fire_control_process",
    "tips": "cooking_tips",
}


RECIPE_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "mode": {
            "type": "string",
            "enum": ["dish", "combo", "missing", "stats"],
            "description": (
                "dish 查指定菜；combo 按食材/技法筛选；missing 查询缺少食材；"
                "stats 查询当前菜谱库收录的菜品总数，不需要 dish。"
            ),
        },
        "dish": {"type": "string", "description": "明确的菜名。"},
        "field": {"type": "string", "enum": RECIPE_FIELDS},
        "show_all": {"type": "boolean"},
        "ingredients": {"type": "array", "items": {"type": "string"}},
        "technique": {"type": "string"},
        "taste": {"type": "string"},
        "cuisine": {"type": "string"},
        "exclude": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["mode"],
}


def _recipe_plan(arguments: dict[str, Any]) -> dict[str, Any]:
    mode = str(arguments.get("mode") or "").strip()
    allowed = set(RECIPE_PARAMETERS["properties"])
    plan = {key: value for key, value in arguments.items() if key in allowed and value not in (None, "", [])}
    
    # P0-2: 兼容别名字段，自动映射到规范名
    field = plan.get("field")
    if field in FIELD_ALIASES:
        plan["field"] = FIELD_ALIASES[field]
    
    # Older prompts and some compatible models express a catalog-count query
    # as dish/count.  Preserve that valid user intent instead of rejecting the
    # call merely because there is intentionally no dish name.
    if mode == "dish" and plan.get("field") == "count" and not plan.get("dish"):
        mode = "stats"
    plan["mode"] = mode
    if mode == "stats":
        plan["intent"] = "graph_meta_query"
    elif mode == "dish":
        if not str(plan.get("dish") or "").strip():
            raise ValueError("dish mode requires dish")
        plan["intent"] = "dish_detail_query"
    elif mode == "combo":
        plan["intent"] = (
            "reverse_entity_query"
            if len(plan.get("ingredients") or []) == 1
            and not any(plan.get(key) for key in ("technique", "taste", "cuisine"))
            else "ingredient_combo_query"
        )
    elif mode == "missing":
        if not str(plan.get("dish") or "").strip():
            raise ValueError("missing mode requires dish")
        plan["intent"] = "missing_ingredients_query"
    else:
        raise ValueError("mode must be dish, combo, missing, or stats")
    return plan


async def _search_recipes(arguments: dict[str, Any]) -> Any:
    plan = _recipe_plan(arguments)
    return await asyncio.to_thread(recipe_query_tool.invoke, {"plan": plan})


async def _web_search(arguments: dict[str, Any]) -> Any:
    query = str(arguments.get("query") or "").strip()
    if not query:
        raise ValueError("web_search requires query")
    return await asyncio.to_thread(web_search_tool.invoke, {"query": query})


def build_agent_tools() -> list[ToolDefinition]:
    """Return a backend-neutral tool set for the active request context."""
    tools = [
        ToolDefinition(
            name="search_recipes",
            description=(
                "查询当前页面选择的本地菜谱数据。用于菜品做法、食材、火候、"
                "技巧、菜谱库总数以及按食材/技法反向查菜；不要自行切换 KG 或 Excel 后端。"
            ),
            parameters=RECIPE_PARAMETERS,
            handler=_search_recipes,
        )
    ]
    if is_web_fallback_enabled():
        tools.append(
            ToolDefinition(
                name="web_search",
                description="仅在本地菜谱没有有效结果，或用户明确要求联网时搜索公开网页。",
                parameters={
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
                handler=_web_search,
            )
        )
    return tools


__all__ = ["RECIPE_PARAMETERS", "build_agent_tools"]
