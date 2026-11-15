"""Evidence-backed dish candidate matching.

This module deliberately separates candidate recall from execution.  A fuzzy
name match is useful for recall, but it is never an authorization to execute a
recipe.  Every candidate returned here is a real dish node from the local
knowledge graph and carries the evidence needed by the confirmation card.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from typing import Any


_QUESTION_SUFFIXES = (
    "怎么做", "如何做", "咋做", "做法", "制作方法", "完整做法",
    "的做法", "的配料", "的用料", "需要什么食材", "有哪些食材",
    "食材", "用料", "材料", "配料", "调料", "调味料",
)
_TECHNIQUE_HINTS = ("煎", "炒", "炸", "炖", "烧", "蒸", "烤", "焖", "拌", "煮", "烙", "煲")
_BREADING_MARKERS = ("面粉", "淀粉", "面包屑", "面包渣", "鸡蛋", "蛋液", "挂糊", "裹粉")


@dataclass(frozen=True)
class DishCandidate:
    candidate_id: str
    dish_name: str
    name_score: float
    technique_score: float
    ingredient_score: float
    intent_score: float
    total_score: float
    techniques: list[str]
    ingredients: list[str]
    evidence: str
    difference: str
    risk: str = ""
    hard_conflicts: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["hard_conflicts"] = list(self.hard_conflicts or [])
        return payload


def _compact(value: Any) -> str:
    return "".join(str(value or "").split()).strip()


def query_core(value: Any) -> str:
    """Remove query-intent wording without using regex rewriting."""
    text = _compact(value)
    changed = True
    while changed:
        changed = False
        for suffix in _QUESTION_SUFFIXES:
            if text.endswith(suffix) and len(text) > len(suffix):
                text = text[: -len(suffix)]
                changed = True
                break
    return text.strip("，。？！? ")


def _relation_names(system: Any, dish_id: Any, relation_type: str) -> list[str]:
    try:
        return [
            str(item.get("name") or "").strip()
            for item in system.executor.get_dish_relations(dish_id, relation_type)
            if str(item.get("name") or "").strip()
        ]
    except Exception:
        return []


def _all_ingredient_names(system: Any, dish_id: Any) -> list[str]:
    try:
        return [
            str(item.get("name") or "").strip()
            for item in system.executor.get_all_ingredients(dish_id)
            if str(item.get("name") or "").strip()
        ]
    except Exception:
        return []


def _extract_requested_terms(query: str, frame: Any = None) -> tuple[list[str], list[str]]:
    text = _compact(query)
    techniques: list[str] = []
    ingredients: list[str] = []
    for slot in getattr(frame, "techniques", []) or []:
        value = str(getattr(slot, "canonical", None) or getattr(slot, "raw", "")).strip()
        if value:
            techniques.append(value)
    for slot in getattr(frame, "ingredients", []) or []:
        value = str(getattr(slot, "canonical", None) or getattr(slot, "raw", "")).strip()
        if value and getattr(slot, "match_mode", "") != "ambiguous":
            ingredients.append(value)
    if not techniques:
        techniques = [marker for marker in _TECHNIQUE_HINTS if marker in text]
    return list(dict.fromkeys(techniques)), list(dict.fromkeys(ingredients))


def _contains_ingredient(requested: str, available: list[str]) -> bool:
    req = _compact(requested).lower()
    if not req:
        return True
    return any(req == _compact(item).lower() or req in _compact(item).lower() or _compact(item).lower() in req for item in available)


def _candidate_difference(
    requested_techniques: list[str],
    requested_ingredients: list[str],
    techniques: list[str],
    ingredients: list[str],
) -> tuple[str, list[str]]:
    differences: list[str] = []
    conflicts: list[str] = []
    for requested in requested_techniques:
        if not any(requested in actual or actual in requested for actual in techniques):
            differences.append(f"未明确包含“{requested}”技法")
            conflicts.append("烹饪技法不一致")
    for requested in requested_ingredients:
        if not _contains_ingredient(requested, ingredients):
            differences.append(f"主要食材未匹配“{requested}”")
            conflicts.append("食材类型不一致")
    if any(marker in ingredients for marker in _BREADING_MARKERS):
        differences.append("包含裹粉/挂蛋液/面包渣相关材料")
    return "；".join(dict.fromkeys(differences)) or "菜名、技法和主要食材均有图谱依据", list(dict.fromkeys(conflicts))


def find_dish_candidates(
    query: str,
    *,
    frame: Any = None,
    system: Any = None,
    limit: int = 3,
    offset: int = 0,
) -> list[DishCandidate]:
    """Recall graph-backed candidates; never return generated dish names."""
    if system is None:
        from backend.recipe.catalog import _get_recipe_v2_system

        system = _get_recipe_v2_system()
    core = query_core(query)
    if not core:
        return []
    requested_techniques, requested_ingredients = _extract_requested_terms(query, frame)
    candidates: list[DishCandidate] = []
    dish_nodes = getattr(getattr(system, "executor", None), "dish_nodes", {}) or {}
    for dish_name, dish_id in dish_nodes.items():
        dish_name = str(dish_name or "").strip()
        if not dish_name:
            continue
        techniques = _relation_names(system, dish_id, "USES_TECHNIQUE")
        ingredients = _all_ingredient_names(system, dish_id)
        name_score = SequenceMatcher(None, core.lower(), dish_name.lower()).ratio()
        if core in dish_name or dish_name in core:
            name_score = max(name_score, 0.9 if core != dish_name else 1.0)
        ingredient_score = 1.0
        if requested_ingredients:
            matched = sum(_contains_ingredient(item, ingredients) for item in requested_ingredients)
            ingredient_score = matched / len(requested_ingredients)
        technique_score = 1.0
        if requested_techniques:
            matched = sum(
                any(requested in actual or actual in requested for actual in techniques)
                for requested in requested_techniques
            )
            technique_score = matched / len(requested_techniques)
        hard_conflicts = []
        if requested_ingredients and ingredient_score == 0:
            hard_conflicts.append("食材类型不一致")
        if requested_techniques and technique_score == 0:
            hard_conflicts.append("烹饪技法不一致")
        # A candidate needs at least one semantic anchor.  This prevents an
        # unrelated high-ratio short name from becoming a confirmation card.
        if name_score < 0.35 and ingredient_score == 0 and technique_score == 0:
            continue
        intent_score = 1.0 if (ingredient_score > 0 and technique_score > 0) else 0.5
        total_score = round(
            0.45 * name_score + 0.3 * ingredient_score + 0.2 * technique_score + 0.05 * intent_score,
            4,
        )
        difference, derived_conflicts = _candidate_difference(
            requested_techniques, requested_ingredients, techniques, ingredients
        )
        hard_conflicts = list(dict.fromkeys([*hard_conflicts, *derived_conflicts]))
        risk = "；".join(hard_conflicts)
        if "裹粉/挂蛋液/面包渣" in difference:
            risk = "包含裹粉/挂蛋液/面包渣，需确认是否符合你的做法"
        candidates.append(
            DishCandidate(
                candidate_id=str(dish_id),
                dish_name=dish_name,
                name_score=round(name_score, 4),
                technique_score=round(technique_score, 4),
                ingredient_score=round(ingredient_score, 4),
                intent_score=round(intent_score, 4),
                total_score=total_score,
                techniques=techniques[:6],
                ingredients=ingredients[:12],
                evidence="本地菜谱知识图谱标准菜名及关联技法、食材",
                difference=difference,
                risk=risk,
                hard_conflicts=hard_conflicts,
            )
        )
    candidates.sort(key=lambda item: (-item.total_score, -item.name_score, item.dish_name))
    start = max(0, int(offset))
    end = start + max(0, int(limit))
    return candidates[start:end]
