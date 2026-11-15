"""Recipe graph instance and entity catalog access."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RECIPE_KG_PATH = PROJECT_ROOT / "config" / "2kg_chem+recipe_fire_12K.pkl"
DEFAULT_ALIAS_PATH = PROJECT_ROOT / "config" / "recipe_aliases.json"

_recipe_v2_system: Any = None
_recipe_v2_path: Path | None = None


def _get_recipe_v2_system(kg_path: str | None = None) -> Any:
    """创建或复用当前知识图谱实例。"""
    global _recipe_v2_system, _recipe_v2_path
    resolved_path = Path(kg_path or DEFAULT_RECIPE_KG_PATH).resolve()
    if _recipe_v2_system is not None and _recipe_v2_path == resolved_path:
        return _recipe_v2_system

    from .system import RecipeQuerySystem

    if not resolved_path.is_file():
        raise FileNotFoundError(str(resolved_path))
    _recipe_v2_system = RecipeQuerySystem(str(resolved_path))
    _recipe_v2_path = resolved_path
    return _recipe_v2_system


def kg_dish_names(kg_path: str | None = None) -> set[str]:
    """返回当前 V2 图谱中的标准菜名。"""
    system = _get_recipe_v2_system(kg_path)
    dishes = getattr(getattr(system, "executor", None), "dish_nodes", {})
    return {str(name) for name in dishes if name}


def kg_dish_variant_ids(kg_path: str | None = None) -> dict[str, set[str]]:
    """Return graph-backed cook ids grouped by dish name for capability checks."""
    system = _get_recipe_v2_system(kg_path)
    variants: dict[str, set[str]] = {}
    for _node_id, attributes in system.graph.nodes(data=True):
        if str(attributes.get("label") or "") != "Dish":
            continue
        dish = str(attributes.get("name") or "").strip()
        cook_id = str(attributes.get("cook_id") or "").strip()
        if dish and cook_id:
            variants.setdefault(dish, set()).add(cook_id)
    return variants


def kg_entity_names(kg_path: str | None = None) -> dict[str, set[str]]:
    """返回当前 V2 图谱的实体节点名。"""
    system = _get_recipe_v2_system(kg_path)
    nodes_by_label = getattr(getattr(system, "executor", None), "all_nodes_by_label", {})
    result: dict[str, set[str]] = {}
    if isinstance(nodes_by_label, dict):
        for label, nodes in nodes_by_label.items():
            if isinstance(nodes, dict):
                result[str(label)] = {str(name) for name in nodes if name}
    return result


def _normalize_v2_field(field: Any, attribute: Any = None) -> str | None:
    raw = str(field or attribute or "").strip()
    if not raw:
        return None
    return {
        "full_recipe": None,
        "method": "cooking_method_desc",
        "cooking_process": "cooking_process",
        "cooking_method": "cooking_method_desc",
        "prep": "prep_process",
        "tips": "cooking_tips",
        "fire": "fire_control_process",
        "ingredients": None,
        "seasonings": None,
        "ingredients_and_seasonings": None,
        "techniques": None,
        "existence": None,
        "count": None,
    }.get(raw, raw)


def _dish_alias_candidates(dish: str) -> list[str]:
    """Return configured graph-node candidates for field-aware disambiguation."""
    if not dish or not DEFAULT_ALIAS_PATH.is_file():
        return [dish] if dish else []
    try:
        payload = json.loads(DEFAULT_ALIAS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [dish]
    if not isinstance(payload, dict):
        return [dish]
    candidates = [dish]
    for canonical, aliases in payload.items():
        values = [str(canonical), *(str(alias) for alias in (aliases or []))]
        if dish not in values:
            continue
        for value in values:
            if value not in candidates:
                candidates.append(value)
    return candidates
