from pathlib import Path


def test_choice_card_is_session_owned_and_can_only_be_consumed_once(tmp_path: Path):
    from backend.card_service import CardStore

    store = CardStore(tmp_path / "cards.sqlite3")
    prompt = store.create_prompt(
        session_id="kg_session",
        backend="kg",
        question="请选择一道虾菜",
        candidates=[
            {"source_id": "r1", "dish_name": "白灼虾"},
            {"source_id": "r2", "dish_name": "油焖大虾"},
        ],
    )
    selected = prompt["options"][0]

    resolved = store.consume(
        prompt_id=prompt["id"],
        candidate_id=selected["candidate_id"],
        session_id="kg_session",
        backend="kg",
    )
    assert resolved["dish_name"] == "白灼虾"

    try:
        store.consume(
            prompt_id=prompt["id"],
            candidate_id=selected["candidate_id"],
            session_id="kg_session",
            backend="kg",
        )
    except ValueError as exc:
        assert "already consumed" in str(exc)
    else:
        raise AssertionError("consumed card must not be reusable")

    other = store.create_prompt(
        session_id="kg_session",
        backend="kg",
        question="再选一道",
        candidates=[{"source_id": "r3", "dish_name": "椒盐虾"}],
    )
    try:
        store.consume(
            prompt_id=other["id"],
            candidate_id=other["options"][0]["candidate_id"],
            session_id="excel_session",
            backend="excel_hybrid",
        )
    except ValueError as exc:
        assert "does not belong" in str(exc)
    else:
        raise AssertionError("cross-session card consumption must fail")
