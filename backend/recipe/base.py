"""Base graph query executor."""

from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher
from typing import Any

from .config import ConfigLoader, DISH_FUZZY_THRESHOLD, FUZZY_THRESHOLD, PANTRY_WHITELIST
from .matching import _normalize_relation


class QueryExecutor:
    def __init__(self, graph, config: ConfigLoader):
        self.graph = graph
        self.config = config
        self._build_indices()

    def _build_indices(self):
        self.dish_nodes = {}
        self.all_nodes_by_label = defaultdict(dict)
        for node_id, attrs in self.graph.nodes(data=True):
            label = attrs.get("label", "")
            name = attrs.get("name", "")
            if not label or not name:
                continue
            self.all_nodes_by_label[label][name] = node_id
            if label == "Dish":
                self.dish_nodes[name] = node_id

    def fuzzy_match(self, query: str, candidates: list[str]) -> tuple[str | None, float]:
        best_match = None
        best_score = 0
        query_lower = query.lower()
        for candidate in candidates:
            if candidate.lower() == query_lower:
                return candidate, 1.0
            if query_lower in candidate.lower():
                score = 0.9
                if score > best_score:
                    best_score = score
                    best_match = candidate
            elif candidate.lower() in query_lower:
                score = 0.8
                if score > best_score:
                    best_score = score
                    best_match = candidate
        if best_score < FUZZY_THRESHOLD:
            for candidate in candidates:
                score = SequenceMatcher(None, query_lower, candidate.lower()).ratio()
                if score > best_score and score >= FUZZY_THRESHOLD:
                    best_score = score
                    best_match = candidate
        return best_match, best_score

    def find_dish(self, dish_name: str) -> tuple[str | None, str, float]:
        if dish_name in self.dish_nodes:
            return self.dish_nodes[dish_name], dish_name, 1.0
        if len(str(dish_name or "").strip()) < 3:
            return None, dish_name, 0.0
        matched_name, score = self.fuzzy_match(dish_name, list(self.dish_nodes.keys()))
        if matched_name and score >= DISH_FUZZY_THRESHOLD:
            return self.dish_nodes[matched_name], matched_name, score
        return None, dish_name, 0.0

    def get_dish_relations(self, dish_id: str, rel_type: str | None = None) -> list[dict]:
        results = []
        for _, target_id, edge_data in self.graph.edges(dish_id, data=True):
            edge_rel = _normalize_relation(edge_data.get("relation") or edge_data.get("type") or "")
            if rel_type and edge_rel != rel_type:
                continue
            target_node = self.graph.nodes[target_id]
            results.append({
                "name": target_node.get("name", "未知"),
                "amount": edge_data.get("amount", ""),
                "relation_type": edge_rel,
                "label": target_node.get("label", ""),
            })
        return results

    def get_dish_attribute(self, dish_id: str, attr_name: str) -> Any:
        return self.graph.nodes[dish_id].get(attr_name, "无数据")

    def get_all_ingredients(self, dish_id: str) -> list[dict]:
        ingredients = []
        rel_map = {
            "USES_MAIN_INGREDIENT": "主料",
            "USES_AUXILIARY_INGREDIENT": "配料",
            "USES_SEASONING": "调味料",
        }
        for _, target_id, edge_data in self.graph.edges(dish_id, data=True):
            rel_type = _normalize_relation(edge_data.get("relation") or edge_data.get("type") or "")
            if rel_type in rel_map:
                target_node = self.graph.nodes[target_id]
                name = target_node.get("name", "未知")
                ingredients.append({
                    "name": name,
                    "amount": edge_data.get("amount", "适量"),
                    "relation_type": rel_type,
                    "relation_label": rel_map.get(rel_type, "其他"),
                    "is_pantry": name in PANTRY_WHITELIST,
                    "node_id": target_id,
                })
        return ingredients
