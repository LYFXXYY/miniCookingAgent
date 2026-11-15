"""Read the versioned Excel recipe source into stable records."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook


SAFE_MEAL_TIMES = {"早餐", "中餐", "午餐", "晚餐", "零食", "夜宵"}


@dataclass(frozen=True)
class ExcelRecipeRecord:
    cook_id: str
    dish_name: str
    technique: str
    taste: str
    cuisine: str
    main_ingredients: str
    auxiliary_ingredients: str
    seasonings: str
    cooking_method: str
    cooking_tips: str
    meal_times: tuple[str, ...]
    prep_process: str
    cooking_process: str


def _text(value: object) -> str:
    return str(value or "").strip()


def _safe_meal_times(value: object) -> tuple[str, ...]:
    text = _text(value)
    if not text:
        return ()
    parts = tuple(item.strip() for item in re.split(r"[|、,，;/；]", text) if item.strip())
    if not parts or any(item not in SAFE_MEAL_TIMES for item in parts):
        return ()
    return tuple(dict.fromkeys(parts))


def load_excel_recipe_records(path: Path | str) -> list[ExcelRecipeRecord]:
    """Load all usable rows without modifying the workbook."""
    workbook = load_workbook(Path(path), read_only=True, data_only=True)
    try:
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)
        headers = tuple(_text(value) for value in next(rows))
        expected = (
            "cook_id",
            "cook_name菜名",
            "technique烹饪技法",
            "taste味道",
            "cuisine菜系",
            "main_ingredients主要食材",
            "auxiliary_ingredients配料",
            "seasonings调味品",
            "cooking_method烹饪方法",
            "cooking_tips烹饪小提示",
            "recommended_eating_time推荐用餐时间",
            "备菜过程",
            "下锅过程",
        )
        if headers[: len(expected)] != expected:
            raise ValueError(f"Excel 菜谱表头不符合预期：{headers!r}")

        records: list[ExcelRecipeRecord] = []
        for row in rows:
            values = tuple(row) + (None,) * max(0, len(expected) - len(row))
            cook_id = _text(values[0])
            dish_name = _text(values[1])
            if not cook_id or not dish_name:
                continue
            records.append(
                ExcelRecipeRecord(
                    cook_id=cook_id,
                    dish_name=dish_name,
                    technique=_text(values[2]),
                    taste=_text(values[3]),
                    cuisine=_text(values[4]),
                    main_ingredients=_text(values[5]),
                    auxiliary_ingredients=_text(values[6]),
                    seasonings=_text(values[7]),
                    cooking_method=_text(values[8]),
                    cooking_tips=_text(values[9]),
                    meal_times=_safe_meal_times(values[10]),
                    prep_process=_text(values[11]),
                    cooking_process=_text(values[12]),
                )
            )
        return records
    finally:
        workbook.close()
