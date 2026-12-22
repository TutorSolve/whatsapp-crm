"""
Backfill `search_tokens` on existing `messages` documents in Firestore.

Usage:
    uv run python scripts/backfill_message_search_tokens.py --database developer --dry-run
    uv run python scripts/backfill_message_search_tokens.py --database developer
"""

import argparse
import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.message_search import build_message_search_tokens


def backfill_message_tokens(db_client, *, dry_run: bool = False, force: bool = False) -> dict:
    """Idempotently populate or refresh `search_tokens` when missing, stale, or forced."""
    messages_ref = db_client.collection("messages")
    docs = list(messages_ref.stream())
    updated = 0
    skipped = 0

    for doc in docs:
        data = doc.to_dict() or {}
        existing = data.get("search_tokens")
        expected = build_message_search_tokens(data.get("text_body"), data.get("media_filename"))
        if not force and existing is not None and existing == expected:
            skipped += 1
            continue

        if not dry_run:
            messages_ref.document(doc.id).update({"search_tokens": expected})
        updated += 1

    return {"total": len(docs), "updated": updated, "skipped": skipped}


def main():
    from dotenv import load_dotenv

    load_dotenv()

    parser = argparse.ArgumentParser(description="Backfill search_tokens for existing messages.")
    parser.add_argument("--dry-run", action="store_true", help="Preview counts without writing to Firestore.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Recompute and overwrite search_tokens even if they already match.",
    )
    parser.add_argument("--database", help="Explicit Firestore database ID (overrides FIRESTORE_DATABASE_ID).")
    parser.add_argument(
        "--allow-default-db",
        action="store_true",
        help="Required confirmation when targeting the (default) Firestore database.",
    )
    args = parser.parse_args()

    target_db = (args.database or os.environ.get("FIRESTORE_DATABASE_ID") or "").strip()
    if args.database:
        os.environ["FIRESTORE_DATABASE_ID"] = target_db
    if (not target_db or target_db == "(default)") and not args.allow_default_db:
        print(
            "Refusing to run against the (default) Firestore database. "
            "Set FIRESTORE_DATABASE_ID / pass --database <name>, or pass --allow-default-db.",
            file=sys.stderr,
        )
        sys.exit(2)

    from app import create_app
    from app.db.firebase import db

    app = create_app()
    with app.app_context():
        if not db.client:
            raise RuntimeError("Firestore is not initialized. Check FIREBASE_SERVICE_ACCOUNT_B64.")
        summary = backfill_message_tokens(db.client, dry_run=args.dry_run, force=args.force)
        mode = "DRY RUN" if args.dry_run else "APPLIED"
        print(f"[{mode}] Message search token backfill summary: {summary}")


if __name__ == "__main__":
    main()
