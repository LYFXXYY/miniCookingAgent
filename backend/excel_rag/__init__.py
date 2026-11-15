"""Excel-backed recipe retrieval with lazy heavy-module imports."""

from .source import ExcelRecipeRecord, load_excel_recipe_records


def build_excel_rag_index(*args, **kwargs):
    from .index_builder import build_excel_rag_index as implementation

    return implementation(*args, **kwargs)


def query_excel_recipe_plan(*args, **kwargs):
    from .adapter import query_excel_recipe_plan as implementation

    return implementation(*args, **kwargs)

__all__ = [
    "ExcelRecipeRecord",
    "build_excel_rag_index",
    "load_excel_recipe_records",
    "query_excel_recipe_plan",
]
