import asyncio
import json


def test_retrieval_backend_uses_same_agent_tools_and_server_controls_web():
    from backend.retrieval_context import request_retrieval_context
    from backend.tool_registry import build_agent_tools

    with request_retrieval_context("kg", allow_web_fallback=False):
        kg_tools = build_agent_tools()
    with request_retrieval_context("excel_hybrid", allow_web_fallback=False):
        excel_tools = build_agent_tools()
    with request_retrieval_context("kg", allow_web_fallback=True):
        web_tools = build_agent_tools()

    assert [tool.name for tool in kg_tools] == ["search_recipes"]
    assert [tool.name for tool in excel_tools] == ["search_recipes"]
    assert kg_tools[0].parameters == excel_tools[0].parameters
    assert [tool.name for tool in web_tools] == ["search_recipes", "web_search"]


def test_stats_mode_returns_kg_catalog_count_without_a_dish_name():
    from backend.retrieval_context import request_retrieval_context
    from backend.tool_registry import build_agent_tools

    with request_retrieval_context("kg", allow_web_fallback=False):
        tool = build_agent_tools()[0]
        result = asyncio.run(tool.handler({"mode": "stats"}))

    assert result["ok"] is True
    assert result["query_type"] == "graph_meta"
    assert result["data"]["dish_count"] > 0


def test_legacy_dish_count_call_is_normalized_to_stats():
    from backend.tool_registry import _recipe_plan

    assert _recipe_plan({"mode": "dish", "field": "count"}) == {
        "mode": "stats",
        "field": "count",
        "intent": "graph_meta_query",
    }


def test_excel_stats_counts_unique_dishes_and_reports_record_count(tmp_path):
    from backend.excel_rag.adapter import query_excel_recipe_plan

    records = []
    for cook_id, dish_name in (("1", "番茄炒蛋"), ("2", "番茄炒蛋"), ("3", "宫保鸡丁")):
        records.append(
            {
                "cook_id": cook_id,
                "dish_name": dish_name,
                "technique": "炒",
                "taste": "咸鲜",
                "cuisine": "家常菜",
                "main_ingredients": "",
                "auxiliary_ingredients": "",
                "seasonings": "",
                "cooking_method": "",
                "cooking_tips": "",
                "meal_times": [],
                "prep_process": "",
                "cooking_process": "",
            }
        )
    (tmp_path / "records.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in records),
        encoding="utf-8",
    )

    result = query_excel_recipe_plan({"mode": "stats"}, index_dir=tmp_path)

    assert result["ok"] is True
    assert result["query_type"] == "graph_meta"
    assert result["data"] == {"dish_count": 2, "record_count": 3}
