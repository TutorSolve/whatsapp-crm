import threading


def test_search_index_ranking_exact_substring_name_and_fuzzy():
    from app.services.search_index import CustomerSearchIndex

    index = CustomerSearchIndex()
    index.upsert("c_exact", "ABF3030", "Sneha")
    index.upsert("c_sub", "XABF999", "Karan")
    index.upsert("c_mid", "ZZF3012", "Meera")
    index.upsert("c_name", "MNO1111", "Rahul Sharma")
    index.upsert("c_other", "QRS8888", "Vikram")

    # Exact code match ranks first
    exact_hits = index.search("ABF3030")
    assert exact_hits[0] == "c_exact"

    # Substring match anywhere in code (e.g. F30, 303, ABF)
    assert "c_exact" in index.search("F30")
    assert "c_mid" in index.search("F30")
    assert "c_exact" in index.search("303")
    assert index.search("abf")[0] == "c_exact"  # ABF prefix/substring

    # Prefix / substring match in whatsapp_name (case-insensitive)
    name_hits = index.search("Rah")
    assert name_hits == ["c_name"]

    # Fuzzy match for minor typos
    assert "c_name" in index.search("Rhaul")
    assert "c_exact" in index.search("ABG3030")

    # Unrelated query returns nothing
    assert index.search("zzzzzzzz") == []


def test_search_index_load_from_db_and_thread_safety(mock_db_client):
    from app.services.search_index import CustomerSearchIndex

    mock_db_client.collection("customers").document("c1").set({
        "id": "c1",
        "masked_id": "AAA1001",
        "whatsapp_name": "Ananya",
    })
    mock_db_client.collection("customers").document("c2").set({
        "id": "c2",
        "masked_id": "BBB2002",
        "whatsapp_name": "Rohan",
    })

    index = CustomerSearchIndex()
    index.load_from_db(mock_db_client)
    assert index.search("AAA1001") == ["c1"]
    assert index.search("Roh") == ["c2"]

    errors = []

    def writer(start_idx: int):
        try:
            for i in range(start_idx, start_idx + 25):
                index.upsert(f"cw_{i}", f"TST{1000 + i}", f"Student {i}")
        except Exception as exc:
            errors.append(exc)

    def reader():
        try:
            for _ in range(30):
                index.search("TST")
                index.search("Student")
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=writer, args=(0,)),
        threading.Thread(target=writer, args=(100,)),
        threading.Thread(target=reader),
        threading.Thread(target=reader),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
