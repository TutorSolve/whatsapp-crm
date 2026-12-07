import argparse
import os
import re
import sys
from datetime import datetime, timezone

# Ensure `backend/` is importable when invoked as `python scripts/migrate_masked_ids.py`.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.security import generate_masked_id

MASKED_ID_PATTERN = re.compile(r"^[A-Z]{3}[0-9]{4}$")


def migrate_customer_masked_ids(db_client, dry_run: bool = False) -> dict[str, int]:
    """Reassign unique AAA1234 masked_id codes to legacy customers in Firestore."""
    customers_ref = db_client.collection("customers")
    docs = list(customers_ref.stream())

    used_codes: set[str] = set()
    to_migrate = []

    for doc in docs:
        data = doc.to_dict() or {}
        current_code = data.get("masked_id") or ""
        if MASKED_ID_PATTERN.fullmatch(current_code) and current_code not in used_codes:
            used_codes.add(current_code)
        else:
            to_migrate.append(doc)

    migrated = 0
    for doc in to_migrate:
        new_code = generate_masked_id()
        while new_code in used_codes:
            new_code = generate_masked_id()
        used_codes.add(new_code)

        if not dry_run:
            customers_ref.document(doc.id).update({
                "masked_id": new_code,
                "updated_at": datetime.now(timezone.utc),
            })
        migrated += 1

    return {
        "total": len(docs),
        "migrated": migrated,
        "skipped": len(docs) - migrated,
    }


def main():
    from dotenv import load_dotenv
    load_dotenv()

    parser = argparse.ArgumentParser(description="Migrate legacy customer masked_ids to AAA1234 format.")
    parser.add_argument("--dry-run", action="store_true", help="Preview migration counts without writing to Firestore.")
    args = parser.parse_args()

    from app import create_app
    from app.db.firebase import db

    app = create_app()
    with app.app_context():
        if not db.client:
            raise RuntimeError("Firestore is not initialized. Check FIREBASE_SERVICE_ACCOUNT_B64.")
        summary = migrate_customer_masked_ids(db.client, dry_run=args.dry_run)
        mode = "DRY RUN" if args.dry_run else "LIVE"
        print(f"[{mode}] total={summary['total']} migrated={summary['migrated']} skipped={summary['skipped']}")


if __name__ == "__main__":
    main()
