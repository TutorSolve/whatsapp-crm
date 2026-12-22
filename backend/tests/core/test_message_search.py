from app.core.message_search import (
    build_message_search_tokens,
    build_message_snippet,
    extract_anchor_token,
    matches_message_query,
)
from app.models.message import Message


def test_build_message_search_tokens_indexes_text_and_filename_prefixes():
    tokens = build_message_search_tokens(
        text_body="Please review your invoice before Friday",
        media_filename="Assignment_2_Final.pdf",
    )
    assert "assignment" in tokens
    assert "as" in tokens
    assert "ass" in tokens
    assert "2" in tokens
    assert "final" in tokens
    assert "pdf" in tokens
    assert "invoice" in tokens
    assert "inv" in tokens
    assert len(tokens) <= 80


def test_extract_anchor_token_prefers_longest_specific_token():
    assert extract_anchor_token("Assignment 2") == "assignment"
    assert extract_anchor_token("  a ") is None
    assert extract_anchor_token("pdf") == "pdf"


def test_matches_message_query_ranks_filename_and_text_phrases():
    ok_file, score_file = matches_message_query(
        "Assignment 2",
        text_body="Attached file",
        media_filename="Assignment 2.pdf",
    )
    ok_text, score_text = matches_message_query(
        "Assignment 2",
        text_body="Did you finish Assignment 2 yesterday?",
        media_filename=None,
    )
    ok_miss, _ = matches_message_query(
        "Assignment 2",
        text_body="Hello there",
        media_filename="notes.txt",
    )

    assert ok_file is True and ok_text is True and ok_miss is False
    assert score_file < score_text


def test_build_message_snippet_highlights_filename_or_window():
    assert build_message_snippet("Assignment", None, "Assignment_2.pdf") == "Assignment_2.pdf"
    assert (
        build_message_snippet("Assignment 2", "Reviewed worksheet", "Assignment_2_Final.pdf")
        == "Assignment_2_Final.pdf"
    )
    long_text = "x" * 100 + " Assignment 2 due tomorrow " + "y" * 100
    snippet = build_message_snippet("Assignment 2", long_text, None, max_len=60)
    assert "Assignment 2" in snippet
    assert len(snippet) <= 66


def test_message_model_automatically_populates_search_tokens():
    msg = Message(
        conversation_id="conv-1",
        sender_type="AGENT",
        message_type="DOCUMENT",
        direction="OUTBOUND",
        delivery_status="SENT",
        text_body="Here is the syllabus",
        media_filename="Week2_Syllabus.pdf",
    )
    payload = msg.to_dict()
    assert "syllabus" in payload["search_tokens"]
    assert "week2" in payload["search_tokens"]


def test_build_message_search_tokens_indexes_late_words_in_long_messages():
    filler = " ".join(f"wordnum{i}" for i in range(40))
    tokens = build_message_search_tokens(
        text_body=f"{filler} scholarship assignment deadline",
        media_filename=None,
    )
    assert "scholarship" in tokens
    assert "assignment" in tokens
    assert "deadline" in tokens
