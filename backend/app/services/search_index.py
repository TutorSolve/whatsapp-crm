from difflib import SequenceMatcher
import threading
from typing import Optional


def _damerau_levenshtein(source: str, target: str) -> int:
    """Compute optimal string alignment distance (treats adjacent transpositions as 1 edit)."""
    len_s, len_t = len(source), len(target)
    if source == target:
        return 0
    if len_s == 0:
        return len_t
    if len_t == 0:
        return len_s

    dp = [[0] * (len_t + 1) for _ in range(len_s + 1)]
    for i in range(len_s + 1):
        dp[i][0] = i
    for j in range(len_t + 1):
        dp[0][j] = j

    for i in range(1, len_s + 1):
        for j in range(1, len_t + 1):
            cost = 0 if source[i - 1] == target[j - 1] else 1
            best = min(
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + cost,
            )
            if (
                i > 1
                and j > 1
                and source[i - 1] == target[j - 2]
                and source[i - 2] == target[j - 1]
            ):
                best = min(best, dp[i - 2][j - 2] + 1)
            dp[i][j] = best

    return dp[len_s][len_t]


class CustomerSearchIndex:
    """Thread-safe in-memory ranked and fuzzy search index over customer codes and names."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[str, tuple[str, str]] = {}
        self._loaded_client_id: Optional[int] = None

    def clear(self) -> None:
        """Reset all indexed entries and loaded state."""
        with self._lock:
            self._entries.clear()
            self._loaded_client_id = None

    def upsert(self, customer_id: str, masked_id: Optional[str], whatsapp_name: Optional[str]) -> None:
        """Insert or update a customer's searchable fields."""
        if not customer_id:
            return
        code = (masked_id or "").strip().lower()
        name = (whatsapp_name or "").strip().lower()
        with self._lock:
            self._entries[customer_id] = (code, name)

    def load_from_db(self, db_client) -> None:
        """Load all customers from Firestore into the in-memory index."""
        if not db_client:
            return
        docs = db_client.collection("customers").stream()
        loaded: dict[str, tuple[str, str]] = {}
        for doc in docs:
            data = doc.to_dict() or {}
            cid = data.get("id") or doc.id
            code = (data.get("masked_id") or "").strip().lower()
            name = (data.get("whatsapp_name") or "").strip().lower()
            loaded[cid] = (code, name)

        with self._lock:
            self._entries = loaded
            self._loaded_client_id = id(db_client)

    def ensure_loaded(self, db_client) -> None:
        """Lazy-load from db_client if not yet loaded for this client instance."""
        if not db_client:
            return
        with self._lock:
            if self._loaded_client_id == id(db_client):
                return
        self.load_from_db(db_client)

    def _score_entry(self, query: str, code: str, name: str) -> Optional[tuple]:
        if code and code == query:
            return (0, 0.0)
        if code and code.startswith(query):
            return (1, float(len(code)))
        if code and query in code:
            return (2, float(code.find(query)))

        if name:
            if name.startswith(query):
                return (3, 0.0)
            name_tokens = name.split()
            for idx, token in enumerate(name_tokens):
                if token.startswith(query):
                    return (3, float(idx + 1))
            if query in name:
                return (4, float(name.find(query)))

        if len(query) < 3:
            return None

        best_fuzzy: Optional[tuple] = None
        candidates: list[str] = []
        if code:
            candidates.append(code)
        if name:
            candidates.append(name)
            candidates.extend(t for t in name.split() if len(t) >= 3)

        for cand in candidates:
            max_dist = 1 if len(query) <= 5 else 2
            if abs(len(cand) - len(query)) > max_dist:
                continue
            dist = _damerau_levenshtein(query, cand)
            ratio = SequenceMatcher(None, query, cand).ratio()
            if dist <= max_dist or (len(query) >= 4 and ratio >= 0.78):
                candidate_score = (5, float(dist), -ratio)
                if best_fuzzy is None or candidate_score < best_fuzzy:
                    best_fuzzy = candidate_score

        return best_fuzzy

    def search(self, query: str) -> list[str]:
        """Return matching customer_ids ordered by relevance."""
        normalized = (query or "").strip().lower()
        if not normalized:
            return []

        with self._lock:
            snapshot = list(self._entries.items())

        scored: list[tuple[tuple, str, str]] = []
        for customer_id, (code, name) in snapshot:
            score = self._score_entry(normalized, code, name)
            if score is not None:
                scored.append((score, code, customer_id))

        scored.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[2] for item in scored]


search_index = CustomerSearchIndex()
