"""Missing-ingredient recipe queries."""

from __future__ import annotations

from difflib import SequenceMatcher

from .base import QueryExecutor
from .config import FUZZY_THRESHOLD


class MissingQueryExecutor(QueryExecutor):
    def execute_missing(self, dish_name: str, user_ingredients: list[str]) -> dict:
        dish_id, matched_name, score = self.find_dish(dish_name)
        if not dish_id:
            return {"success": False, "error": f"未找到菜品: {dish_name}",
                    "human_readable": f"未找到菜品「{dish_name}」。"}

        all_ingredients = self.get_all_ingredients(dish_id)
        needed_items = [ing for ing in all_ingredients if not ing["is_pantry"]]

        matched_items = []
        matched_names = set()
        for user_ing in user_ingredients:
            best_match = None
            best_score = 0
            for ing in needed_items:
                if ing["name"] in matched_names:
                    continue
                ing_name = ing["name"]
                if ing_name.lower() == user_ing.lower():
                    best_match = ing
                    best_score = 1.0
                    break
                if user_ing.lower() in ing_name.lower() or ing_name.lower() in user_ing.lower():
                    score = 0.9
                    if score > best_score:
                        best_score = score
                        best_match = ing
                if best_score < FUZZY_THRESHOLD:
                    score = SequenceMatcher(None, user_ing.lower(), ing_name.lower()).ratio()
                    if score > best_score and score >= FUZZY_THRESHOLD:
                        best_score = score
                        best_match = ing
            if best_match:
                matched_items.append({**best_match, "user_input": user_ing, "match_score": best_score})
                matched_names.add(best_match["name"])

        missing_items = [ing for ing in needed_items if ing["name"] not in matched_names]
        total_needed = len(needed_items)
        matched_count = len(matched_items)
        coverage = matched_count / total_needed if total_needed > 0 else 0

        lines = [f"【{matched_name} 食材清单】"]
        lines.append(f"已有食材：{'、'.join(user_ingredients)}")
        if matched_items:
            lines.append(f"已匹配（{matched_count}/{total_needed}）：")
            for m in matched_items:
                tag = "（模糊匹配）" if m.get("match_score", 1.0) < 1.0 else ""
                lines.append(f"  - {m['name']}（{m['amount']}）{tag}")
        if missing_items:
            lines.append(f"还缺：")
            for m in missing_items:
                lines.append(f"  - {m['name']}（{m['amount']}）")
        else:
            lines.append("无需额外购买食材。")

        return {
            "success": True,
            "dish_name": matched_name,
            "coverage": round(coverage, 2),
            "matched_count": matched_count,
            "total_needed": total_needed,
            "matched": [{"name": m["name"], "amount": m["amount"]} for m in matched_items],
            "missing": [{"name": m["name"], "amount": m["amount"]} for m in missing_items],
            "human_readable": "\n".join(lines),
        }
