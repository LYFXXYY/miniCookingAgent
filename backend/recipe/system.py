"""Recipe knowledge-graph system facade."""

from __future__ import annotations

import os
import pickle
from collections import defaultdict
from pathlib import Path

from .base import QueryExecutor
from .combo import ComboQueryExecutor
from .config import (
    ATTRIBUTE_CONFIG_PATH,
    ConfigLoader,
    DEFAULT_KG_PATH,
    ENTITY_CONFIG_PATH,
    KEYWORD_CONFIG_PATH,
    RELATION_CONFIG_PATH,
)
from .matching import _normalize_relation
from .missing import MissingQueryExecutor


class RecipeQuerySystem:
    def __init__(self, kg_path: str | Path | None = None):
        resolved = Path(kg_path or DEFAULT_KG_PATH).resolve()
        self.kg_path = str(resolved)
        self.config = ConfigLoader(
            str(ENTITY_CONFIG_PATH), str(RELATION_CONFIG_PATH),
            str(ATTRIBUTE_CONFIG_PATH), str(KEYWORD_CONFIG_PATH),
        )
        self.graph = self._load_graph()
        self.executor = QueryExecutor(self.graph, self.config)
        self.combo_executor = ComboQueryExecutor(self.graph, self.config)
        self.missing_executor = MissingQueryExecutor(self.graph, self.config)

    def _load_graph(self):
        if not os.path.exists(self.kg_path):
            raise FileNotFoundError(f"知识图谱文件不存在: {self.kg_path}")
        with open(self.kg_path, "rb") as f:
            return pickle.load(f)

    def query_dish(self, dish_name: str, field: str | None = None,
                   show_ingredients: bool = False,
                   show_techniques: bool = False,
                   show_seasonings: bool = False,
                   show_all: bool = False) -> dict:
        dish_id, matched_name, score = self.executor.find_dish(dish_name)
        if not dish_id:
            return {"success": False, "error": f"未找到菜品: {dish_name}",
                    "human_readable": f"未找到菜品「{dish_name}」。"}

        node_data = self.graph.nodes[dish_id]
        is_fuzzy = score < 1.0
        valid_attrs = {}
        for k, v in node_data.items():
            if k not in ("label", "name", "created_at") and not k.startswith("_"):
                if v and str(v).lower() not in ("nan", "none", "null", ""):
                    valid_attrs[k] = v

        relations = defaultdict(list)
        for _, target_id, edge_data in self.graph.edges(dish_id, data=True):
            rel_type = _normalize_relation(edge_data.get("relation") or edge_data.get("type") or "")
            target_node = self.graph.nodes[target_id]
            target_name = target_node.get("name", "未知")
            amount = edge_data.get("amount", "")
            rel_label = rel_type
            for row in self.config.relation_config:
                if row.get("relation_type") == rel_type:
                    rel_label = row.get("query_keywords_forward", rel_type).split(";")[0]
                    break
            relations[rel_label].append({"name": target_name, "amount": amount, "type": rel_type})

        if field:
            attr_value = node_data.get(field, "无数据")
            fuzzy_warn = f"模糊匹配到「{matched_name}」\n\n" if is_fuzzy else ""
            return {"success": True, "dish_name": matched_name, "field": field, "value": attr_value,
                    "available_attributes": sorted(valid_attrs),
                    "available_relations": sorted(relations),
                    "human_readable": f"{fuzzy_warn}【{matched_name} - {field}】\n{attr_value}"}

        if show_ingredients or show_all:
            ings = self.executor.get_all_ingredients(dish_id)
            relations["食材清单"] = [{"name": ing["name"], "amount": ing["amount"], "type": ing["relation_type"]} for ing in ings]
        if show_techniques or show_all:
            techs = self.executor.get_dish_relations(dish_id, "USES_TECHNIQUE")
            relations["技法"] = [{"name": t["name"], "amount": t["amount"], "type": t["relation_type"]} for t in techs]
        if show_seasonings or show_all:
            seas = self.executor.get_dish_relations(dish_id, "USES_SEASONING")
            relations["调味料"] = [{"name": s["name"], "amount": s["amount"], "type": s["relation_type"]} for s in seas]

        fuzzy_warn = f"模糊匹配到「{matched_name}」\n\n" if is_fuzzy else ""
        lines = [f"{fuzzy_warn}{matched_name} 完整档案"]
        lines.append("基本信息：")
        for attr, val in valid_attrs.items():
            lines.append(f"{attr}: {val}")
        if relations:
            lines.append("关联信息：")
            for rel_label, items in relations.items():
                for item in items:
                    amt = f"（{item['amount']}）" if item["amount"] else ""
                    lines.append(f"  - {item['name']}{amt} [{rel_label}]")

        return {"success": True, "dish_name": matched_name, "attributes": valid_attrs,
                "relations": dict(relations), "available_attributes": sorted(valid_attrs),
                "available_relations": sorted(relations), "is_fuzzy": is_fuzzy,
                "human_readable": "\n".join(lines)}

    def query_ingredients(self, ingredients: list[str], exclude: list[str] | None = None,
                          limit: int = 20) -> dict:
        result = self.combo_executor.execute_combo(ingredients=ingredients, exclude=exclude, limit=limit)
        if not result["success"]:
            return {"success": False, "human_readable": f"未找到包含食材「{', '.join(ingredients)}」的菜式。"}
        return result

    def query_combo(self, ingredients: list[str] | None = None,
                    technique: str | None = None, taste: str | None = None,
                    cuisine: str | None = None, mealtime: str | None = None,
                    exclude: list[str] | None = None, limit: int = 20,
                    randomize: bool = False,
                    main_ingredient_only: bool = False,
                    dish_category: str | None = None) -> dict:
        return self.combo_executor.execute_combo(
            ingredients=ingredients, technique=technique, taste=taste,
            cuisine=cuisine, mealtime=mealtime, exclude=exclude, limit=limit,
            randomize=randomize, main_ingredient_only=main_ingredient_only,
            dish_category=dish_category)

    def query_missing(self, dish_name: str, ingredients: list[str]) -> dict:
        return self.missing_executor.execute_missing(dish_name, ingredients)
