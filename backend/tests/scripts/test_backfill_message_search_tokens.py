from scripts.backfill_message_search_tokens import backfill_message_tokens


def test_backfill_message_search_tokens_is_idempotent_and_supports_dry_run(app, mock_db_client):
    mock_db_client.collection("messages").document("m-missing").set({
        "id": "m-missing",
        "conversation_id": "conv-1",
        "text_body": "Here is Assignment 2",
        "media_filename": "Assignment_2.pdf",
    })
    mock_db_client.collection("messages").document("m-done").set({
        "id": "m-done",
        "conversation_id": "conv-1",
        "text_body": "Already indexed",
        "search_tokens": ["already", "indexed"],
    })

    dry = backfill_message_tokens(mock_db_client, dry_run=True)
    # m-missing has no tokens and m-done has stale tokens missing 2-char prefixes
    assert dry == {"total": 2, "updated": 2, "skipped": 0}
    assert "search_tokens" not in mock_db_client.collection("messages").document("m-missing").get().to_dict()

    run = backfill_message_tokens(mock_db_client, dry_run=False)
    assert run == {"total": 2, "updated": 2, "skipped": 0}
    updated = mock_db_client.collection("messages").document("m-missing").get().to_dict()
    assert "assignment" in updated["search_tokens"]
    assert "pdf" in updated["search_tokens"]
    refreshed = mock_db_client.collection("messages").document("m-done").get().to_dict()
    assert "al" in refreshed["search_tokens"]

    repeat = backfill_message_tokens(mock_db_client, dry_run=False)
    assert repeat == {"total": 2, "updated": 0, "skipped": 2}

    forced = backfill_message_tokens(mock_db_client, dry_run=False, force=True)
    assert forced == {"total": 2, "updated": 2, "skipped": 0}
