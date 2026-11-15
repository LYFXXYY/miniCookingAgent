"""Backend-neutral, compact evidence projection for recipe ToolResults."""

from __future__ import annotations

from typing import Any, Iterable

from backend.tool_result import make_tool_result


PROJECTION_VERSION = "1.0"
QUERY_TYPE_ALIASES = {
    "missing": "missing_ingredients",
    "relation_vector": "dish_detail",
}
MISSING_TEXT_MARKERS = {"无数据", "暂无数据", "none", "null", "n/a", "nan"}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _first_text(*values: Any) -> str:
    return next((text for value in values if (text := _text(value))), "")


def _evidence_text(value: Any) -> str:
    text = _text(value)
    return "" if text.lower() in MISSING_TEXT_MARKERS else text


def _relation_items(relations: dict[str, Any], relation_type: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for values in relations.values():
        if not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict) or _text(item.get("type")) != relation_type:
                continue
            name, amount = _text(item.get("name")), _text(item.get("amount"))
            identity = (name, amount)
            if name and identity not in seen:
                seen.add(identity)
                items.append({"name": name, "amount": amount})
    return items


def _format_items(items: Iterable[dict[str, str]]) -> str:
    return "、".join(
        f"{item['name']}（{item['amount']}）" if item.get("amount") else item["name"]
        for item in items
        if item.get("name")
    )


def _ingredient_labels(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    labels: list[str] = []
    for item in value:
        if isinstance(item, dict):
            name, amount = _text(item.get("name")), _text(item.get("amount"))
            label = f"{name}（{amount}）" if name and amount else name
        else:
            label = _text(item)
        if label and label not in labels:
            labels.append(label)
    return labels


def _full_recipe_from_graph(data: dict[str, Any]) -> str:
    attributes = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
    relations = data.get("relations") if isinstance(data.get("relations"), dict) else {}
    main = _format_items(_relation_items(relations, "USES_MAIN_INGREDIENT"))
    auxiliary = _format_items(_relation_items(relations, "USES_AUXILIARY_INGREDIENT"))
    seasonings = _format_items(_relation_items(relations, "USES_SEASONING"))
    sections = (
        ("主要食材", main),
        ("配料", auxiliary),
        ("调味品", seasonings),
        ("备菜过程", attributes.get("prep_process")),
        ("完整做法", attributes.get("cooking_method_desc")),
        ("下锅过程", attributes.get("cooking_process")),
        ("火力和时间", attributes.get("fire_control_process")),
        ("烹饪提示", attributes.get("cooking_tips")),
    )
    return "\n".join(
        f"{label}：{_evidence_text(value)}" for label, value in sections if _evidence_text(value)
    )


def _field_value(data: dict[str, Any], plan: dict[str, Any], field: str) -> str:
    direct = _evidence_text(data.get("value"))
    if direct:
        return direct
    attributes = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
    relations = data.get("relations") if isinstance(data.get("relations"), dict) else {}
    matches = data.get("matches") if isinstance(data.get("matches"), list) else []
    if matches and isinstance(matches[0], dict) and _evidence_text(matches[0].get("text")):
        return _evidence_text(matches[0].get("text"))
    if field == "full_recipe":
        return _full_recipe_from_graph(data)
    attribute = {
        "method": "cooking_method_desc",
        "cooking_method": "cooking_method_desc",
        "prep": "prep_process",
        "prep_process": "prep_process",
        "cooking_process": "cooking_process",
        "fire": "fire_control_process",
        "fire_control_process": "fire_control_process",
        "tips": "cooking_tips",
        "cooking_tips": "cooking_tips",
    }.get(field)
    if attribute:
        return _evidence_text(attributes.get(attribute))
    if field == "ingredients":
        return "、".join(
            value for value in (
                _format_items(_relation_items(relations, "USES_MAIN_INGREDIENT")),
                _format_items(_relation_items(relations, "USES_AUXILIARY_INGREDIENT")),
            ) if value
        )
    if field == "seasonings":
        return _format_items(_relation_items(relations, "USES_SEASONING"))
    if field == "ingredients_and_seasonings":
        sections = (
            ("主要食材", _format_items(_relation_items(relations, "USES_MAIN_INGREDIENT"))),
            ("配料", _format_items(_relation_items(relations, "USES_AUXILIARY_INGREDIENT"))),
            ("调味品", _format_items(_relation_items(relations, "USES_SEASONING"))),
        )
        return "\n".join(f"{label}：{value}" for label, value in sections if value)
    return _evidence_text(plan.get("field_value"))


def _available_fields(data: dict[str, Any]) -> list[str]:
    record = data.get("record") if isinstance(data.get("record"), dict) else {}
    attributes = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
    values = {**record, **attributes}
    mapping = {
        "cooking_method": "full_recipe",
        "cooking_method_desc": "full_recipe",
        "prep_process": "prep",
        "cooking_process": "cooking_process",
        "fire_control_process": "fire",
        "cooking_tips": "tips",
        "main_ingredients": "ingredients",
        "seasonings": "seasonings",
    }
    available = {public for raw, public in mapping.items() if _evidence_text(values.get(raw))}
    relations = data.get("relations") if isinstance(data.get("relations"), dict) else {}
    if _relation_items(relations, "USES_MAIN_INGREDIENT") or _relation_items(relations, "USES_AUXILIARY_INGREDIENT"):
        available.add("ingredients")
    if _relation_items(relations, "USES_SEASONING"):
        available.add("seasonings")
    return sorted(available)


def _dish_name(data: dict[str, Any], plan: dict[str, Any]) -> str:
    return _first_text(data.get("dish_name"), data.get("standard_dish"), data.get("dish"), plan.get("dish"))


def _cook_id(data: dict[str, Any], meta: dict[str, Any]) -> str:
    attributes = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
    return _first_text(data.get("cook_id"), attributes.get("cook_id"), meta.get("cook_id"))


def _candidate(
    item: dict[str, Any], *, fallback_dish: str = "", include_variant_context: bool = False
) -> dict[str, Any] | None:
    dish = _first_text(
        item.get("dish_name"), item.get("standard_dish"), item.get("dish"), item.get("name"), fallback_dish
    )
    if not dish:
        return None
    score = next(
        (float(value) for key in ("rrf_score", "match_score", "score", "confidence")
         if (value := item.get(key)) is not None),
        None,
    )
    compact: dict[str, Any] = {"dish_name": dish}
    cook_id = _text(item.get("cook_id"))
    if cook_id:
        compact["cook_id"] = cook_id
    if score is not None:
        compact["score"] = round(score, 8)
    matched_constraints = item.get("matched_constraints")
    if isinstance(matched_constraints, dict) and matched_constraints:
        compact["matched_constraints"] = {
            str(key): value
            for key, value in matched_constraints.items()
            if value not in (None, "", [])
        }
    if include_variant_context:
        for key in ("cuisine", "technique"):
            value = _text(item.get(key))
            if value:
                compact[key] = value
    return compact


def _candidate_list(
    data: dict[str, Any], *, fallback_dish: str = "", include_variant_context: bool = False
) -> list[dict[str, Any]]:
    raw_items: list[Any] = []
    for key in ("candidates", "dishes", "items"):
        values = data.get(key)
        if isinstance(values, list):
            raw_items.extend(values)
    groups = data.get("groups") if isinstance(data.get("groups"), list) else []
    for group in groups:
        if isinstance(group, dict) and isinstance(group.get("items"), list):
            raw_items.extend(group["items"])
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_items:
        compact = _candidate(
            item, fallback_dish=fallback_dish, include_variant_context=include_variant_context
        ) if isinstance(item, dict) else None
        if compact is None:
            continue
        identity = (_text(compact.get("dish_name")), _text(compact.get("cook_id")))
        if identity not in seen:
            seen.add(identity)
            candidates.append(compact)
    return candidates


def _project_data(
    result: dict[str, Any], plan: dict[str, Any], query_type: str
) -> dict[str, Any] | None:
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    dish = _dish_name(data, plan)
    cook_id = _cook_id(data, meta)

    if query_type == "dish_detail":
        field = _first_text(data.get("field"), plan.get("field"), plan.get("attribute"), "full_recipe")
        value = _field_value(data, plan, field)
        projected: dict[str, Any] = {"dish_name": dish, "field": field, "value": value}
        if cook_id:
            projected["cook_id"] = cook_id
        available = _available_fields(data)
        if available:
            projected["available_fields"] = available
        return projected

    if query_type == "dish_existence":
        projected = {"dish_name": dish}
        if cook_id:
            projected["cook_id"] = cook_id
        score = data.get("score")
        if score is not None:
            projected["score"] = score
        candidates = _candidate_list(data)
        if candidates:
            projected["candidates"] = candidates
        return projected

    if query_type in {"recommendation", "combo", "compound_recommendation"}:
        candidates = _candidate_list(data)
        return {"candidates": candidates, "count": len(candidates)}

    if query_type == "missing_ingredients":
        required = _ingredient_labels(data.get("required_ingredients") or data.get("required"))
        available = _ingredient_labels(
            data.get("available_ingredients") or data.get("available") or data.get("matched")
        )
        missing = _ingredient_labels(data.get("missing_ingredients") or data.get("missing"))
        if not required:
            required = list(dict.fromkeys([*available, *missing]))
        projected = {
            "dish_name": dish,
            "required_ingredients": required,
            "available_ingredients": available,
            "missing_ingredients": missing,
        }
        if cook_id:
            projected["cook_id"] = cook_id
        return projected

    if query_type == "graph_meta":
        projected = {"dish_count": int(data.get("dish_count") or 0)}
        if data.get("record_count") is not None:
            projected["record_count"] = int(data.get("record_count") or 0)
        return projected

    if query_type == "dish_resolution":
        candidates = _candidate_list(data, fallback_dish=dish, include_variant_context=True)
        return {
            "dish_name": dish,
            "requires_confirmation": bool(data.get("requires_confirmation")),
            "candidates": candidates,
        }

    projected = {key: data[key] for key in ("dish_name", "dish", "requires_confirmation") if key in data}
    candidates = _candidate_list(data)
    if candidates:
        projected["candidates"] = candidates
    return projected or None


def _compact_meta(result: dict[str, Any], backend: str) -> dict[str, Any]:
    raw = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    compact: dict[str, Any] = {
        "retrieval_backend": backend,
        "projection_version": PROJECTION_VERSION,
    }
    for key in (
        "match_mode", "confidence", "cook_id", "web_search_offer", "strict_no_match",
        "choice_prompt", "confidence_gate",
    ):
        if key in raw:
            compact[key] = raw[key]
    chunk_ids = list(raw.get("evidence_chunks") or []) if isinstance(raw.get("evidence_chunks"), list) else []
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    for item in data.get("candidates") or []:
        if isinstance(item, dict) and _text(item.get("chunk_id")):
            chunk_ids.append(_text(item.get("chunk_id")))
    compact["evidence"] = {
        "source": _text(result.get("source")) or backend,
        "chunk_ids": list(dict.fromkeys(str(value) for value in chunk_ids))[:10],
    }
    return compact


def project_recipe_evidence(
    result: dict[str, Any], *, plan: dict[str, Any], backend: str
) -> dict[str, Any]:
    """Project backend-specific output into the shared compact ToolResult evidence schema."""
    if not isinstance(result, dict) or result.get("tool") != "recipe_query_tool":
        return result
    raw_query_type = _text(result.get("query_type")) or "unknown"
    query_type = QUERY_TYPE_ALIASES.get(raw_query_type, raw_query_type)
    projected_data = _project_data(result, plan, query_type)
    meta = _compact_meta(result, backend)
    ok = bool(result.get("ok"))
    renderable_by_type = bool(
        isinstance(projected_data, dict)
        and (
            (query_type == "dish_detail" and _text(projected_data.get("value")))
            or (query_type == "dish_existence" and _text(projected_data.get("dish_name")))
            or (
                query_type in {"recommendation", "combo", "compound_recommendation"}
                and projected_data.get("candidates")
            )
            or (query_type == "missing_ingredients" and _text(projected_data.get("dish_name")))
            or query_type == "graph_meta"
        )
    )
    has_renderable_success = ok and renderable_by_type
    return make_tool_result(
        tool="recipe_query_tool",
        query_type=query_type,
        ok=ok,
        source=_text(result.get("source")) or backend,
        data=projected_data,
        message="" if has_renderable_success else _text(result.get("message")),
        web_fallback_allowed=bool(result.get("web_fallback_allowed")),
        error=result.get("error") if isinstance(result.get("error"), dict) else None,
        meta=meta,
    )


def render_projected_recipe_answer(result: dict[str, Any]) -> str:
    """Render a deterministic answer from compact projected recipe evidence."""
    if not isinstance(result, dict) or result.get("tool") != "recipe_query_tool":
        return ""
    if result.get("ok") is not True:
        return _text(result.get("message"))
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    query_type = _text(result.get("query_type"))
    dish = _text(data.get("dish_name")) or "这道菜"
    if query_type == "dish_detail":
        value = _text(data.get("value"))
        field = _text(data.get("field")) or "菜谱"
        return f"【{dish} - {field}】\n{value}" if value else _text(result.get("message"))
    if query_type == "dish_existence":
        return f"本地菜谱库有收录「{dish}」。"
    if query_type in {"recommendation", "combo", "compound_recommendation"}:
        candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
        names = [_text(item.get("dish_name")) for item in candidates if isinstance(item, dict)]
        names = [name for name in names if name]
        if names:
            return "\n".join(
                [f"找到 {len(names)} 道符合条件的菜谱："]
                + [f"{index}. {name}" for index, name in enumerate(names, start=1)]
            )
        return _text(result.get("message"))
    if query_type == "missing_ingredients":
        missing = [str(value) for value in data.get("missing_ingredients") or [] if str(value)]
        return (
            f"制作「{dish}」还缺：{'、'.join(missing)}。"
            if missing else f"制作「{dish}」所需主要食材和配料已齐全。"
        )
    if query_type == "graph_meta":
        return f"本地菜谱库当前收录 {int(data.get('dish_count') or 0)} 道菜。"
    return _text(result.get("message"))
