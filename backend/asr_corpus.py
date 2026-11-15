"""Build a compact ASR vocabulary artifact from normalized recipe records."""

from __future__ import annotations

import re
from typing import Protocol


class RecipeCorpusRecord(Protocol):
    dish_name: str
    main_ingredients: str
    auxiliary_ingredients: str
    seasonings: str
    technique: str
    prep_process: str
    cooking_process: str
    cooking_method: str


DEFAULT_ARTIFACT_MAX_CHARS = 6000
_TERM_SPLIT_PATTERN = re.compile(r"[、,，;；/|\s]+")
_POWER_PATTERN = re.compile(r"(?:微火|文火|小火|中小火|中火|中大火|大火|旺火|猛火|急火|武火)")
_COOKING_ACTIONS = (
    "焯水", "焯烫", "煸炒", "翻炒", "爆炒", "滑炒", "快炒", "慢炒", "干煸",
    "油炸", "煎炸", "炸制", "煎制", "蒸制", "炖煮", "焖煮", "熬煮", "汆烫",
    "腌制", "调味", "勾芡", "收汁", "淋油", "过油", "沥干", "切丝", "切片",
    "切块", "剁碎", "搅拌", "抓匀", "装盘",
)


def _split_terms(value: str) -> list[str]:
    return [item.strip() for item in _TERM_SPLIT_PATTERN.split(value) if 1 < len(item.strip()) <= 24]


def _append_unique(target: list[str], seen: set[str], values: list[str] | tuple[str, ...]) -> None:
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            target.append(text)


def _domain_terms(records: list[RecipeCorpusRecord]) -> dict[str, list[str]]:
    dishes: list[str] = []
    ingredients: list[str] = []
    techniques: list[str] = []
    powers: list[str] = []
    actions: list[str] = []
    seen: set[str] = set()
    process_text = ""
    for record in records:
        _append_unique(dishes, seen, [record.dish_name])
    for record in records:
        _append_unique(ingredients, seen, _split_terms(record.main_ingredients))
        _append_unique(ingredients, seen, _split_terms(record.auxiliary_ingredients))
        _append_unique(ingredients, seen, _split_terms(record.seasonings))
        _append_unique(techniques, seen, _split_terms(record.technique))
        process_text += f"{record.prep_process}\n{record.cooking_process}\n{record.cooking_method}\n"
    _append_unique(powers, seen, list(dict.fromkeys(_POWER_PATTERN.findall(process_text))))
    _append_unique(actions, seen, [item for item in _COOKING_ACTIONS if item in process_text])
    return {
        "菜名": dishes,
        "食材与调味品": ingredients,
        "烹饪技法": techniques,
        "火力": powers,
        "烹饪动作": actions,
    }


def build_corpus_from_records(
    records: list[RecipeCorpusRecord],
    max_chars: int = DEFAULT_ARTIFACT_MAX_CHARS,
) -> str:
    if max_chars <= 0:
        return ""
    sections = _domain_terms(records)
    heading = "中餐菜谱领域词汇。"

    def fit_section(label: str, terms: list[str], budget: int) -> str:
        value = f"\n{label}："
        for term in terms:
            addition = ("、" if not value.endswith("：") else "") + term
            if len(value) + len(addition) > budget:
                break
            value += addition
        return value

    category_weights = {
        "食材与调味品": 0.25,
        "烹饪技法": 0.08,
        "火力": 0.04,
        "烹饪动作": 0.08,
    }
    tail_sections = [
        fit_section(label, sections[label], max(16, int(max_chars * weight)))
        for label, weight in category_weights.items()
    ]
    dish_budget = max(16, max_chars - len(heading) - sum(map(len, tail_sections)))
    dish_section = fit_section("菜名", sections["菜名"], dish_budget)
    return (heading + dish_section + "".join(tail_sections))[:max_chars]
