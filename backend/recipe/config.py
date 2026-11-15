"""Recipe graph paths and query thresholds."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT = PROJECT_ROOT
ENTITY_CONFIG_PATH = PROJECT_ROOT / "config" / "recepi" / "entity_config.csv"
RELATION_CONFIG_PATH = PROJECT_ROOT / "config" / "recepi" / "relation_config.csv"
ATTRIBUTE_CONFIG_PATH = PROJECT_ROOT / "config" / "recepi" / "attribute_config.csv"
KEYWORD_CONFIG_PATH = PROJECT_ROOT / "config" / "recepi" / "keyword_config.json"
DEFAULT_KG_PATH = PROJECT_ROOT / "config" / "2kg_chem+recipe_fire_12K.pkl"
FUZZY_THRESHOLD = 0.6
DISH_FUZZY_THRESHOLD = 0.85

RELATION_ALIASES = {
    "USES_AUXILIARY": "USES_AUXILIARY_INGREDIENT",
}

PANTRY_WHITELIST = {
    "姜", "生姜", "老姜", "嫩姜", "仔姜",
    "蒜", "大蒜", "蒜头", "蒜瓣", "姜蒜", "葱姜蒜",
    "葱", "葱花", "香葱", "小葱", "大葱", "洋葱",
    "香菜", "香菜末", "芫荽",
    "盐", "食盐", "细盐", "粗盐",
    "糖", "白糖", "冰糖", "红糖", "砂糖",
    "酱油", "生抽", "老抽", "味极鲜", "蒸鱼豉油",
    "料酒", "黄酒", "花雕酒", "米酒", "白酒",
    "醋", "米醋", "陈醋", "香醋", "白醋",
    "蚝油", "鱼露", "豉油",
    "鸡精", "味精", "鸡粉", "高汤精",
    "胡椒粉", "白胡椒粉", "黑胡椒粉", "花椒粉", "五香粉", "十三香",
    "淀粉", "生粉", "玉米淀粉", "土豆淀粉", "红薯淀粉",
    "食用油", "植物油", "花生油", "菜籽油", "玉米油", "葵花籽油", "橄榄油",
    "香油", "芝麻油", "花椒油", "辣椒油", "红油",
    "豆瓣酱", "甜面酱", "番茄酱", "沙茶酱", "芝麻酱", "花生酱", "辣椒酱", "剁椒",
    "孜然", "孜然粉", "辣椒粉", "花椒", "八角", "桂皮", "香叶", "草果", "丁香",
    "咖喱粉", "咖喱块", "芥末", "芥末酱",
    "蜂蜜", "糖浆", "麦芽糖",
    "芝麻", "白芝麻", "黑芝麻",
    "水", "清水", "开水", "温水", "凉水",
    "高汤", "鸡汤", "骨头汤", "牛骨汤", "猪骨汤",
    "鸡蛋", "蛋清", "蛋黄",
}

_MEAT_FAMILY_MARKERS = ("猪肉", "牛肉", "鸡肉", "羊肉", "鸭肉")


class ConfigLoader:
    def __init__(self, entity_path: str, relation_path: str,
                 attr_path: str, keyword_path: str):
        self.entity_config = self._load_csv(entity_path)
        self.relation_config = self._load_csv(relation_path)
        self.attr_config = self._load_csv(attr_path)
        self.keyword_config = self._load_json(keyword_path)

    def _load_csv(self, path: str) -> list[dict]:
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def _load_json(self, path: str) -> dict:
        if not os.path.exists(path):
            return {}
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
