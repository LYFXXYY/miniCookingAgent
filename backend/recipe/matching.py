"""Ingredient-family and graph-relation matching helpers."""

from __future__ import annotations

import json

from .config import ROOT, RELATION_ALIASES, _MEAT_FAMILY_MARKERS


_RECOMMENDATION_FAMILY_KEYS: tuple[str, ...] | None = None
_RECOMMENDATION_FAMILY_ALIASES: dict[str, str] | None = None


def _ingredient_family_keys() -> tuple[str, ...]:
    global _RECOMMENDATION_FAMILY_KEYS
    if _RECOMMENDATION_FAMILY_KEYS is not None:
        return _RECOMMENDATION_FAMILY_KEYS
    path = ROOT / "config" / "recommendation_aliases.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    groups = data.get("ingredient", {}) if isinstance(data, dict) else {}
    keys = groups.keys() if isinstance(groups, dict) else []
    _RECOMMENDATION_FAMILY_KEYS = tuple(
        sorted(
            (str(key).lower().replace("（", "(").replace("）", ")") for key in keys),
            key=len,
            reverse=True,
        )
    )
    return _RECOMMENDATION_FAMILY_KEYS


def _ingredient_family_aliases() -> dict[str, str]:
    global _RECOMMENDATION_FAMILY_ALIASES
    if _RECOMMENDATION_FAMILY_ALIASES is not None:
        return _RECOMMENDATION_FAMILY_ALIASES
    path = ROOT / "config" / "recommendation_aliases.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    groups = data.get("ingredient", {}) if isinstance(data, dict) else {}
    aliases: dict[str, str] = {}
    if isinstance(groups, dict):
        for canonical, values in groups.items():
            family = str(canonical).lower().replace("（", "(").replace("）", ")")
            for value in [canonical, *(values if isinstance(values, list) else [])]:
                normalized = str(value).strip().lower().replace("（", "(").replace("）", ")")
                if normalized:
                    aliases.setdefault(normalized, family)
    _RECOMMENDATION_FAMILY_ALIASES = aliases
    return aliases


def _ingredient_family(value: str) -> str:
    normalized = str(value or "").strip().lower().replace("（", "(").replace("）", ")")
    alias_family = _ingredient_family_aliases().get(normalized)
    if alias_family:
        return alias_family
    for key in _ingredient_family_keys():
        if not key:
            continue
        if key in _MEAT_FAMILY_MARKERS:
            if normalized == key or normalized.startswith(key + "("):
                return key
            continue
        if key in normalized:
            return key
    return ""


def _ingredient_family_root(value: str) -> str:
    family = _ingredient_family(value)
    return family.split("(", 1)[0]


def _meat_family_root(value: str) -> str:
    normalized = str(value or "").strip().lower().replace("（", "(").replace("）", ")")
    for marker in _MEAT_FAMILY_MARKERS:
        if normalized == marker or normalized.startswith(marker + "("):
            return marker
    return ""


def _normalize_relation(rel: str) -> str:
    """关系名兼容处理。"""
    return RELATION_ALIASES.get(rel, rel)
