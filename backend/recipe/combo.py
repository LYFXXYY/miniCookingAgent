"""Ingredient, scenario and reverse-entity recipe queries."""

from __future__ import annotations

import random
from difflib import SequenceMatcher
from typing import Any

from .base import QueryExecutor
from .config import FUZZY_THRESHOLD, _MEAT_FAMILY_MARKERS
from .matching import _ingredient_family, _ingredient_family_root, _meat_family_root, _normalize_relation


class ComboQueryExecutor(QueryExecutor):
    @staticmethod
    def _is_cold_dish(dish_name: str, dish_id: str, graph: Any) -> bool:
        """Require explicit cold-dish evidence for strict cold-dish queries."""
        name = str(dish_name or "")
        if any(marker in name for marker in ("凉菜", "凉拌", "冷菜", "冷片", "冷面", "凉粉")):
            return True
        for _, target_id, edge_data in graph.edges(dish_id, data=True):
            relation = _normalize_relation(edge_data.get("relation") or edge_data.get("type") or "")
            if relation != "USES_TECHNIQUE":
                continue
            technique = str(graph.nodes[target_id].get("name") or "")
            if technique in {"拌", "腌"}:
                return True
        return False

    @staticmethod
    def _ingredient_match(req_ing: str, ingredient: dict) -> tuple[float, float]:
        """Return (match quality, role weight) for one requested ingredient."""
        name = str(ingredient.get("name") or "")
        req = str(req_ing or "")
        if not name or not req:
            return 0.0, 0.0
        req_lower = req.lower()
        name_lower = name.lower()
        if req_lower in {"鸡", "鸡肉"} and any(
            egg_marker in name_lower for egg_marker in ("鸡蛋", "蛋清", "蛋黄")
        ):
            return 0.0, 0.0
        req_family = _ingredient_family(req)
        name_family = _ingredient_family(name)
        req_root = _ingredient_family_root(req)
        name_root = _ingredient_family_root(name) or _meat_family_root(name)
        if req_root and name_root and req_root in _MEAT_FAMILY_MARKERS and req_root != name_root:
            return 0.0, 0.0
        if req_root in _MEAT_FAMILY_MARKERS and any(marker in name_lower for marker in _MEAT_FAMILY_MARKERS):
            if name_root != req_root:
                return 0.0, 0.0
        if req_lower == name_lower:
            quality = 1.0
        elif req_lower in name_lower or name_lower in req_lower:
            quality = 0.88
        else:
            quality = SequenceMatcher(None, req_lower, name_lower).ratio()
            if quality < FUZZY_THRESHOLD:
                return 0.0, 0.0

        role_weight = {
            "USES_MAIN_INGREDIENT": 1.0,
            "USES_AUXILIARY_INGREDIENT": 0.62,
            "USES_SEASONING": 0.22,
        }.get(str(ingredient.get("relation_type") or ""), 0.35)
        return quality, role_weight

    def execute_combo(self, ingredients: list[str] | None = None,
                      technique: str | None = None,
                      taste: str | None = None,
                      cuisine: str | None = None,
                      mealtime: str | None = None,
                      exclude: list[str] | None = None,
                      limit: int = 20,
                      randomize: bool = False,
                      main_ingredient_only: bool = False,
                      dish_category: str | None = None) -> dict:
        candidates = []
        total_count = 0
        exclude = exclude or []

        for dish_name, dish_id in self.dish_nodes.items():
            if dish_category == "cold_dish" and not self._is_cold_dish(dish_name, dish_id, self.graph):
                continue
            dish_ingredients = self.get_all_ingredients(dish_id)
            dish_techniques = self.get_dish_relations(dish_id, "USES_TECHNIQUE")
            dish_tastes = self.get_dish_relations(dish_id, "HAS_TASTE")
            dish_cuisines = self.get_dish_relations(dish_id, "BELONGS_TO_CUISINE")
            matched_ingredients: list[dict[str, Any]] = []
            matched_technique = None
            matched_taste = None
            matched_cuisine = None
            if exclude:
                exclusion_evidence = [
                    dish_name,
                    *(item["name"] for item in dish_ingredients),
                    *(item["name"] for item in dish_techniques),
                    *(item["name"] for item in dish_tastes),
                    *(item["name"] for item in dish_cuisines),
                ]
                if any(
                    str(exclusion).lower() in str(value).lower()
                    for exclusion in exclude
                    for value in exclusion_evidence
                    if str(exclusion).strip() and str(value).strip()
                ):
                    continue

            if ingredients:
                dish_ing = dish_ingredients
                if main_ingredient_only:
                    dish_ing = [
                        item for item in dish_ing
                        if item.get("relation_type") == "USES_MAIN_INGREDIENT"
                    ]
                matched_scores = []
                all_matched = True
                for req_ing in ingredients:
                    matches = [self._ingredient_match(req_ing, ing) for ing in dish_ing]
                    best_quality, best_role = max(matches, default=(0.0, 0.0))
                    if best_quality <= 0:
                        all_matched = False
                        break
                    matched_scores.append((best_quality, best_role))
                    best_index = max(
                        range(len(dish_ing)),
                        key=lambda idx: matches[idx][0] if idx < len(matches) else 0.0,
                        default=-1,
                    )
                    if best_index >= 0:
                        matched_item = dish_ing[best_index]
                        matched_ingredients.append({
                            "requested": req_ing,
                            "matched": matched_item.get("name"),
                            "role": matched_item.get("relation_type"),
                            "quality": round(best_quality, 4),
                        })
                if not all_matched:
                    continue
                match_score = sum(quality * (0.65 + 0.35 * role) for quality, role in matched_scores)
                name_lower = dish_name.lower()
                for req_ing in ingredients:
                    if str(req_ing).lower() in name_lower:
                        match_score += 0.18

            relation_score = 0.0
            if technique:
                matched_technique, tech_score = self.fuzzy_match(
                    technique, [t["name"] for t in dish_techniques]
                )
                if not matched_technique:
                    continue
                relation_score += tech_score

            if taste:
                matched_taste, taste_score = self.fuzzy_match(taste, [t["name"] for t in dish_tastes])
                if not matched_taste:
                    continue
                relation_score += taste_score

            if cuisine:
                matched_cuisine, cuisine_score = self.fuzzy_match(cuisine, [c["name"] for c in dish_cuisines])
                if not matched_cuisine:
                    continue
                relation_score += cuisine_score

            if mealtime:
                mealtimes = self.get_dish_relations(dish_id, "SUITABLE_FOR")
                matched_mealtime, _ = self.fuzzy_match(mealtime, [m["name"] for m in mealtimes])
                if not matched_mealtime:
                    continue

            total_count += 1
            matched_constraints: dict[str, Any] = {}
            if matched_ingredients:
                matched_constraints["ingredients"] = [
                    str(item.get("requested") or "").strip()
                    for item in matched_ingredients
                    if str(item.get("requested") or "").strip()
                ]
            if matched_technique:
                matched_constraints["technique"] = technique
            if matched_taste:
                matched_constraints["taste"] = taste
            if matched_cuisine:
                matched_constraints["cuisine"] = cuisine
            candidates.append({
                    "dish_name": dish_name,
                    "dish_id": dish_id,
                    "ingredients": [ing["name"] for ing in dish_ingredients],
                    "techniques": [t["name"] for t in dish_techniques],
                    "tastes": [t["name"] for t in dish_tastes],
                    "cuisines": [c["name"] for c in dish_cuisines],
                    "matched_ingredients": matched_ingredients if ingredients else [],
                    "matched_constraints": matched_constraints,
                    "match_score": round((match_score if ingredients else 0.0) + relation_score, 4),
                })

        if randomize:
            random.SystemRandom().shuffle(candidates)
        else:
            candidates.sort(key=lambda item: (-float(item.get("match_score", 0.0)), str(item.get("dish_name") or "")))
        results = candidates[: max(0, int(limit))]

        cond_parts = []
        if ingredients:
            cond_parts.append(f"包含食材：{', '.join(ingredients)}")
        if technique:
            cond_parts.append(f"技法：{technique}")
        if taste:
            cond_parts.append(f"味道：{taste}")
        if cuisine:
            cond_parts.append(f"菜系：{cuisine}")

        lines = []
        if not results:
            lines.append(f"未找到符合条件的菜式。查询条件：{'；'.join(cond_parts) or '（无）'}")
        else:
            if total_count > len(results):
                lines.append(f"找到 {total_count} 道符合条件的菜式（展示前 {len(results)} 道）：")
            else:
                lines.append(f"找到 {total_count} 道符合条件的菜式：")
            for idx, dish in enumerate(results, 1):
                lines.append(f"{idx}. {dish['dish_name']}")
                if dish.get("matched_ingredients"):
                    role_labels = {
                        "USES_MAIN_INGREDIENT": "主料",
                        "USES_AUXILIARY_INGREDIENT": "配料",
                    }
                    matched = "、".join(
                        f"{item.get('requested')}（{role_labels.get(item.get('role'), '食材')}）"
                        for item in dish["matched_ingredients"]
                    )
                    lines.append(f"   匹配：{matched}")
                if dish.get("techniques"):
                    lines.append(f"   技法：{', '.join(dish['techniques'])}")
                if dish.get("tastes"):
                    lines.append(f"   味道：{', '.join(dish['tastes'])}")
                if dish.get("cuisines"):
                    lines.append(f"   菜系：{', '.join(dish['cuisines'])}")
            if ingredients and len(ingredients) > 1:
                lines.append("")
                lines.append("想看哪一道的完整做法？")

        return {
            "success": total_count > 0,
            "count": total_count,
            "dishes": results,
            "human_readable": "\n".join(lines),
        }
