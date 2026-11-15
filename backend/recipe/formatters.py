"""Pure formatting helpers for structured recipe results."""

from __future__ import annotations

import re
from typing import Any


def _has_field_value(result: dict, field: str | None) -> bool:
    if not field:
        return bool(result.get("success"))
    value = result.get("value")
    return value is not None and str(value).strip() not in {"", "无数据", "None", "null"}


def _format_amount(name: Any, amount: Any) -> str:
    name_text = str(name or "").strip()
    amount_text = str(amount or "").strip()
    return f"{name_text}（{amount_text}）" if amount_text else name_text


def _relation_items(relations: dict, relation_type: str, *keys: str) -> list[dict]:
    """Read one ingredient category while tolerating old/new relation labels."""
    items: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for key in keys:
        for item in relations.get(key, []) or []:
            if str(item.get("type") or "") != relation_type:
                continue
            identity = (str(item.get("name") or ""), str(item.get("amount") or ""))
            if identity not in seen:
                seen.add(identity)
                items.append(item)
    return items


def _ingredient_categories(relations: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """Return main ingredients, auxiliary ingredients, and seasonings."""
    main = _relation_items(relations, "USES_MAIN_INGREDIENT", "主要食材")
    auxiliary = _relation_items(relations, "USES_AUXILIARY_INGREDIENT", "配料", "USES_AUXILIARY_INGREDIENT")
    seasonings = _relation_items(relations, "USES_SEASONING", "调味品", "调味料")
    if not main or not auxiliary or not seasonings:
        food_list = relations.get("食材清单", []) or []
        if not main:
            main = [item for item in food_list if item.get("type") == "USES_MAIN_INGREDIENT"]
        if not auxiliary:
            auxiliary = [item for item in food_list if item.get("type") == "USES_AUXILIARY_INGREDIENT"]
        if not seasonings:
            seasonings = [item for item in food_list if item.get("type") == "USES_SEASONING"]
    return main, auxiliary, seasonings


def _format_ingredient_sections(relations: dict, *, include_seasonings: bool = True) -> list[str]:
    main, auxiliary, seasonings = _ingredient_categories(relations)
    lines: list[str] = []
    if main:
        lines.append("主要食材：" + "、".join(_format_amount(item.get("name"), item.get("amount")) for item in main))
    if auxiliary:
        lines.append("配料：" + "、".join(_format_amount(item.get("name"), item.get("amount")) for item in auxiliary))
    if include_seasonings and seasonings:
        lines.append("调味品：" + "、".join(_format_amount(item.get("name"), item.get("amount")) for item in seasonings))
    return lines


def _format_steps(text: Any) -> list[str]:
    """Split numbered recipe text into readable lines without inventing steps."""
    raw = str(text or "").strip().replace("；", ";")
    if not raw or raw in {"无数据", "None", "null"}:
        return []
    parts = re.split(r"(?:(?<=^)|(?<=[;；]))\s*(?=(?:\d+[.、]|步骤\d+[-—:：]))", raw)
    steps = [part.strip(" ;；") for part in parts if part.strip(" ;；")]
    return steps or [raw]


def _format_full_recipe_result(result: dict) -> str:
    """Render a graph archive as a user-facing complete recipe."""
    dish = str(result.get("dish_name") or "这道菜").strip()
    attributes = result.get("attributes") if isinstance(result.get("attributes"), dict) else {}
    relations = result.get("relations") if isinstance(result.get("relations"), dict) else {}

    lines = [f"根据本地菜谱图谱，{dish}可以这样做：", "", "用料：", ""]
    lines.extend(_format_ingredient_sections(relations))

    method_steps = _format_steps(attributes.get("cooking_method_desc"))
    prep_steps = _format_steps(attributes.get("prep_process"))
    cooking_steps = _format_steps(attributes.get("cooking_process"))
    if method_steps:
        lines.extend(["", "做法：", "", *method_steps])
    elif prep_steps or cooking_steps:
        lines.extend(["", "做法：", "", *prep_steps, *cooking_steps])

    fire_steps = _format_steps(attributes.get("fire_control_process"))
    if fire_steps:
        lines.extend(["", "火力和时间：", "", *fire_steps])

    lines.extend(["", "以上内容来自本地菜谱知识图谱。"])
    return "\n".join(lines)


def _format_ingredients_result(result: dict, *, seasonings_only: bool = False) -> str:
    dish = str(result.get("dish_name") or "这道菜").strip()
    relations = result.get("relations") if isinstance(result.get("relations"), dict) else {}
    lines = [f"根据本地菜谱图谱，{dish}需要准备这些食材：", ""]
    if seasonings_only:
        sections = _format_ingredient_sections(relations, include_seasonings=True)
        sections = [line for line in sections if line.startswith("调味品：")]
    else:
        sections = _format_ingredient_sections(relations)
    lines.extend(sections or ["暂时没有记录完整的用料信息。"])
    lines.extend(["", "如果你想继续，我也可以接着告诉你这道菜的备菜和做法。"])
    return "\n".join(lines)


def _reliable_cooking_tips(value: Any) -> bool:
    """Reject known graph-field pollution instead of presenting it as advice."""
    text = str(value or "").strip()
    if not text or text in {"无数据", "None", "null"}:
        return False
    meal_markers = ("早餐", "午餐", "中餐", "晚餐", "零食", "夜宵")
    if any(marker in text for marker in meal_markers) and not any(
        marker in text for marker in ("注意", "避免", "不宜", "需", "应", "不要")
    ):
        return False
    return True


def _post_pot_steps(value: Any) -> list[str]:
    """Keep only steps from the first explicit cooking-in-pot action onward."""
    steps = _format_steps(value)
    markers = (
        "下锅", "入锅", "放锅", "锅内", "锅里", "锅中", "炒锅",
        "烧热", "爆香", "煮沸", "烧开", "加热",
    )
    for index, step in enumerate(steps):
        if any(marker in step for marker in markers):
            return steps[index:]
    return []


def _format_cooking_process_result(result: dict, *, post_pot_only: bool = False) -> str:
    dish = str(result.get("dish_name") or "这道菜").strip()
    value = result.get("value")
    steps = _post_pot_steps(value) if post_pot_only else _format_steps(value)
    if not steps:
        if post_pot_only:
            return f"根据本地菜谱图谱，{dish}暂无可单独定位的下锅后步骤。"
        return f"根据本地菜谱图谱，{dish}暂无可靠的烹饪步骤记录。"
    title = "下锅后的做法" if post_pot_only else "烹饪步骤"
    return "\n".join([f"根据本地菜谱图谱，{dish}的{title}如下：", "", *steps])
