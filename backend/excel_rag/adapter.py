"""QueryPlan adapter for the Excel hybrid-retrieval backend."""

from __future__ import annotations

import random
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

import numpy as np

from backend.tool_result import make_tool_result

from .index_store import load_index_records, resolve_index_dir
from .retriever import hybrid_search
from .source import ExcelRecipeRecord


FIELD_TO_ATTRIBUTE = {
    "full_recipe": "cooking_method",
    "method": "cooking_method",
    "cooking_method": "cooking_method",
    "prep": "prep_process",
    "prep_process": "prep_process",
    "cooking_process": "cooking_process",
    "fire": "cooking_process",
    "fire_control_process": "cooking_process",
    "tips": "cooking_tips",
    "cooking_tips": "cooking_tips",
    "ingredients": "main_ingredients",
    "seasonings": "seasonings",
    "techniques": "technique",
    "cuisine": "cuisine",
    "taste": "taste",
}
MIN_DENSE_CONFIDENCE = 0.45


def _list_values(plan: dict[str, Any], plural: str, singular: str) -> list[str]:
    values = plan.get(plural)
    if isinstance(values, list):
        return [str(item).strip() for item in values if str(item).strip()]
    value = str(plan.get(singular) or "").strip()
    return [value] if value else []


def _metadata_values(value: str) -> set[str]:
    raw = str(value or "").strip()
    if not raw:
        return set()
    return {raw, *(item.strip() for item in re.split(r"[、,，;；|/]", raw) if item.strip())}


def _ingredient_items(value: str) -> list[str]:
    items: list[str] = []
    for raw in re.split(r"[、,，;；|/]", str(value or "")):
        cleaned = re.sub(
            r"\s*\d+(?:\.\d+)?\s*(?:克|千克|公斤|斤|两|个|只|条|勺|毫升|ml)?$",
            "",
            raw,
            flags=re.IGNORECASE,
        ).strip()
        if cleaned and cleaned not in items:
            items.append(cleaned)
    return items


def _filter_variants(records: list[ExcelRecipeRecord], plan: dict[str, Any]) -> list[ExcelRecipeRecord]:
    cuisines = _list_values(plan, "cuisines", "cuisine")
    techniques = _list_values(plan, "techniques", "technique")
    ingredients = _list_values(plan, "ingredients", "ingredient")
    filtered = list(records)
    if cuisines:
        filtered = [item for item in filtered if any(value in _metadata_values(item.cuisine) for value in cuisines)]
    if techniques:
        filtered = [item for item in filtered if any(value in _metadata_values(item.technique) for value in techniques)]
    if ingredients:
        filtered = [
            item for item in filtered
            if all(value in f"{item.main_ingredients};{item.auxiliary_ingredients}" for value in ingredients)
        ]
    return filtered


def _matching_records(records: list[ExcelRecipeRecord], plan: dict[str, Any]) -> list[ExcelRecipeRecord]:
    cuisines = _list_values(plan, "cuisines", "cuisine")
    techniques = _list_values(plan, "techniques", "technique")
    ingredients = _list_values(plan, "ingredients", "ingredient")
    tastes = _list_values(plan, "tastes", "taste")
    exclusions = [str(item).strip() for item in plan.get("exclude", []) if str(item).strip()]
    matched: list[ExcelRecipeRecord] = []
    for item in records:
        ingredient_text = f"{item.main_ingredients};{item.auxiliary_ingredients}"
        searchable = f"{item.dish_name};{item.cuisine};{item.technique};{item.taste};{ingredient_text};{item.seasonings}"
        if cuisines and not any(value in _metadata_values(item.cuisine) for value in cuisines):
            continue
        if techniques and not any(value in _metadata_values(item.technique) for value in techniques):
            continue
        if tastes and not any(value in item.taste for value in tastes):
            continue
        if ingredients and not all(value in ingredient_text for value in ingredients):
            continue
        if exclusions and any(value in searchable for value in exclusions):
            continue
        matched.append(item)
    return matched


def record_field_value(record: ExcelRecipeRecord, requested_field: str) -> str:
    """Project one record into the public recipe-field contract."""
    if requested_field == "full_recipe":
        sections = (
            ("主要食材", record.main_ingredients),
            ("配料", record.auxiliary_ingredients),
            ("调味品", record.seasonings),
            ("备菜过程", record.prep_process),
            ("完整做法", record.cooking_method),
            ("下锅与火力过程", record.cooking_process),
            ("烹饪提示", record.cooking_tips),
        )
        return "\n".join(f"{label}：{value}" for label, value in sections if str(value or "").strip())
    attribute = FIELD_TO_ATTRIBUTE.get(requested_field, "cooking_method")
    return str(getattr(record, attribute) or "")


def _dish_detail_result(record: ExcelRecipeRecord, plan: dict[str, Any]) -> dict[str, Any]:
    requested_field = str(plan.get("field") or plan.get("attribute") or "full_recipe")
    value = record_field_value(record, requested_field)
    data = {
        "cook_id": record.cook_id,
        "dish_name": record.dish_name,
        "field": requested_field,
        "value": value,
        "record": asdict(record),
    }
    return make_tool_result(
        tool="recipe_query_tool",
        query_type="dish_detail",
        ok=bool(value),
        source="excel_rag",
        data=data,
        message=f"【{record.dish_name} - {requested_field}】\n{value}" if value else f"Excel 菜谱中没有记录{record.dish_name}的{requested_field}。",
        meta={
            "retrieval_backend": "excel_hybrid",
            "match_mode": "exact",
            "cook_id": record.cook_id,
            "evidence_chunks": [f"{record.cook_id}:{requested_field}:0"],
        },
    )


def query_excel_recipe_plan(
    plan: dict[str, Any],
    *,
    index_dir: Path | str | None = None,
    random_seed: int | None = None,
    encode_query: Callable[[str], np.ndarray] | None = None,
) -> dict[str, Any]:
    """Execute a structured recipe plan against indexed Excel records."""
    resolved = resolve_index_dir(index_dir)
    records = list(load_index_records(str(resolved)))
    intent = str(plan.get("intent") or "dish_detail_query")
    mode = str(plan.get("mode") or "dish")
    dish = str(plan.get("dish") or "").strip()

    if mode == "stats" or intent == "graph_meta_query":
        dish_count = len({item.dish_name for item in records if item.dish_name})
        record_count = len(records)
        return make_tool_result(
            tool="recipe_query_tool",
            query_type="graph_meta",
            ok=True,
            source="excel_rag",
            data={"dish_count": dish_count, "record_count": record_count},
            message=(
                f"Excel 菜谱库当前收录 {dish_count} 种菜，"
                f"共 {record_count} 条菜谱记录。"
            ),
            meta={"retrieval_backend": "excel_hybrid", "match_mode": "exact"},
        )

    if mode == "dish" or intent in {"dish_detail_query", "dish_existence_query"}:
        variants = [item for item in records if item.dish_name == dish]
        if not variants:
            return make_tool_result(
                tool="recipe_query_tool",
                query_type="dish_detail" if intent != "dish_existence_query" else "dish_existence",
                ok=False,
                source="excel_rag",
                data={"dish_name": dish, "candidates": []},
                message=f"Excel 菜谱库未找到「{dish}」。需要时可以选择联网搜索。",
                web_fallback_allowed=False,
                meta={"retrieval_backend": "excel_hybrid", "match_mode": "none", "web_search_offer": True},
            )
        filtered = _filter_variants(variants, plan)
        if not filtered:
            return make_tool_result(
                tool="recipe_query_tool",
                query_type="dish_resolution",
                ok=False,
                source="excel_rag",
                data={
                    "dish_name": dish,
                    "candidates": [
                        {"cook_id": item.cook_id, "cuisine": item.cuisine, "technique": item.technique}
                        for item in variants
                    ],
                },
                message=f"Excel 菜谱中有「{dish}」，但没有符合指定菜系/技法/食材的版本。",
                web_fallback_allowed=False,
                meta={"retrieval_backend": "excel_hybrid", "match_mode": "constraint_mismatch"},
            )
        preferred_cook_id = str(plan.get("preferred_cook_id") or "").strip()
        preferred = next((item for item in filtered if item.cook_id == preferred_cook_id), None)
        selected = preferred or (random.Random(random_seed).choice(filtered) if len(filtered) > 1 else filtered[0])
        if intent == "dish_existence_query":
            return make_tool_result(
                tool="recipe_query_tool", query_type="dish_existence", ok=True, source="excel_rag",
                data={"dish_name": selected.dish_name, "cook_id": selected.cook_id},
                message=f"Excel 菜谱库有收录「{selected.dish_name}」。",
                meta={"retrieval_backend": "excel_hybrid", "match_mode": "exact", "cook_id": selected.cook_id},
            )
        return _dish_detail_result(selected, plan)

    if mode == "missing" or intent == "missing_ingredients_query":
        variants = [item for item in records if item.dish_name == dish]
        if not variants:
            return make_tool_result(
                tool="recipe_query_tool", query_type="missing_ingredients", ok=False, source="excel_rag",
                data={"dish_name": dish, "missing_ingredients": []},
                message=f"Excel 菜谱库未找到「{dish}」，无法计算缺少食材。",
                web_fallback_allowed=False,
                meta={"retrieval_backend": "excel_hybrid", "match_mode": "none", "web_search_offer": True},
            )
        preferred_cook_id = str(plan.get("preferred_cook_id") or "").strip()
        selected = next((item for item in variants if item.cook_id == preferred_cook_id), None)
        selected = selected or (random.Random(random_seed).choice(variants) if len(variants) > 1 else variants[0])
        required = _ingredient_items(f"{selected.main_ingredients};{selected.auxiliary_ingredients}")
        available = _list_values(plan, "ingredients", "ingredient")
        missing = [
            item for item in required
            if not any(_norm in item or item in _norm for _norm in available)
        ]
        return make_tool_result(
            tool="recipe_query_tool", query_type="missing_ingredients", ok=True, source="excel_rag",
            data={
                "dish_name": selected.dish_name,
                "cook_id": selected.cook_id,
                "required_ingredients": required,
                "available_ingredients": available,
                "missing_ingredients": missing,
            },
            message=(
                f"制作「{selected.dish_name}」还缺：{'、'.join(missing)}。"
                if missing else f"制作「{selected.dish_name}」所需主要食材和配料已齐全。"
            ),
            meta={"retrieval_backend": "excel_hybrid", "match_mode": "exact", "cook_id": selected.cook_id},
        )

    if mode == "combo" or intent in {
        "ingredient_combo_query", "scenario_recommendation_query", "reverse_entity_query"
    }:
        filtered = _matching_records(records, plan)
        source_text = str(plan.get("source_text") or "").strip()
        if not source_text:
            source_text = " ".join(
                [
                    *_list_values(plan, "ingredients", "ingredient"),
                    *_list_values(plan, "cuisines", "cuisine"),
                    *_list_values(plan, "techniques", "technique"),
                    *_list_values(plan, "tastes", "taste"),
                ]
            ).strip() or "菜谱推荐"
        ranked, trace = hybrid_search(
            source_text,
            index_dir=resolved,
            field="profile",
            allowed_cook_ids=[item.cook_id for item in filtered],
            encode_query=encode_query,
            channel_top_k=30,
            limit=max(int(plan.get("limit") or 5) * 3, 30),
        ) if filtered else ([], {"field": "profile", "bm25_top_k": 30, "dense_top_k": 30, "rrf_k": 60})
        by_id = {item.cook_id: item for item in filtered}
        candidates: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        has_exact_constraints = bool(
            _list_values(plan, "ingredients", "ingredient")
            or _list_values(plan, "cuisines", "cuisine")
            or _list_values(plan, "techniques", "technique")
            or _list_values(plan, "tastes", "taste")
            or plan.get("exclude")
        )
        for hit in ranked:
            reliable = (
                has_exact_constraints
                or bool(hit.get("dual_channel"))
                or (
                    hit.get("bm25_rank") is not None
                    and float(hit.get("dense_score") or 0.0) >= MIN_DENSE_CONFIDENCE
                )
            )
            if not reliable:
                continue
            record = by_id.get(str(hit.get("cook_id")))
            if record is None or record.dish_name in seen_names:
                continue
            seen_names.add(record.dish_name)
            matched_constraints = {
                key: value
                for key, value in {
                    "ingredients": _list_values(plan, "ingredients", "ingredient"),
                    "cuisine": _list_values(plan, "cuisines", "cuisine"),
                    "technique": _list_values(plan, "techniques", "technique"),
                    "taste": _list_values(plan, "tastes", "taste"),
                }.items()
                if value
            }
            candidates.append(
                {
                    "cook_id": record.cook_id,
                    "dish_name": record.dish_name,
                    "cuisine": record.cuisine,
                    "technique": record.technique,
                    "taste": record.taste,
                    "main_ingredients": record.main_ingredients,
                    "matched_constraints": matched_constraints,
                    "rrf_score": hit.get("rrf_score"),
                    "bm25_rank": hit.get("bm25_rank"),
                    "dense_rank": hit.get("dense_rank"),
                    "dual_channel": hit.get("dual_channel"),
                    "chunk_id": hit.get("chunk_id"),
                }
            )
            if len(candidates) >= int(plan.get("limit") or 5):
                break
        query_type = "recommendation" if intent in {
            "ingredient_combo_query", "scenario_recommendation_query"
        } else "combo"
        message = "\n".join(
            [f"找到 {len(candidates)} 道符合条件的 Excel 菜谱："]
            + [f"{index}. {item['dish_name']}" for index, item in enumerate(candidates, start=1)]
        )
        return make_tool_result(
            tool="recipe_query_tool", query_type=query_type, ok=bool(candidates), source="excel_rag",
            data={"candidates": candidates, "count": len(candidates)},
            message=message if candidates else "Excel 菜谱库没有找到可靠候选。需要时可以选择联网搜索。",
            web_fallback_allowed=False,
            meta={
                "retrieval_backend": "excel_hybrid",
                "match_mode": "hybrid_rrf" if candidates else "none",
                "retrieval_trace": trace,
                "confidence_gate": {
                    "exact_constraints": has_exact_constraints,
                    "minimum_dense_score": MIN_DENSE_CONFIDENCE,
                    "accepted_candidates": len(candidates),
                },
                "web_search_offer": not candidates,
            },
        )

    return make_tool_result(
        tool="recipe_query_tool", query_type="unsupported", ok=False, source="excel_rag",
        message=f"Excel RAG 暂不支持查询模式：{mode}/{intent}",
        meta={"retrieval_backend": "excel_hybrid", "match_mode": "none"},
    )
