import argparse
import os
import sys
from datetime import datetime, timezone

# Ensure `backend/` is importable when invoked directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def backfill_customer_countries(db_client, dry_run: bool = False) -> dict[str, int]:
    """Populate country_code and country_name on existing customer records missing them."""
    from app.core.phone_utils import extract_country_from_phone
    from app.core.security import decrypt_phone

    customers_ref = db_client.collection("customers")
    docs = list(customers_ref.stream())

    updated = 0
    skipped = 0
    failed = 0

    for doc in docs:
        data = doc.to_dict() or {}
        if data.get("country_name") and data.get("country_code"):
            skipped += 1
            continue

        encrypted_phone = data.get("real_phone_number_encrypted")
        if not encrypted_phone:
            failed += 1
            continue

        try:
            raw_phone = decrypt_phone(encrypted_phone)
        except ValueError:
            if isinstance(encrypted_phone, str) and encrypted_phone.startswith("gAAAAA"):
                # Do not overwrite with "Unknown" when ENCRYPTION_KEY does not match.
                failed += 1
                continue
            raw_phone = encrypted_phone

        country_code, country_name = extract_country_from_phone(raw_phone)
        if not dry_run:
            customers_ref.document(doc.id).update({
                "country_code": country_code,
                "country_name": country_name,
                "updated_at": datetime.now(timezone.utc),
            })
        updated += 1

    return {
        "total": len(docs),
        "updated": updated,
        "skipped": skipped,
        "failed": failed,
    }


def main():
    from dotenv import load_dotenv
    # Load .env BEFORE importing app.* so config/security keys reflect the target DB.
    load_dotenv()

    parser = argparse.ArgumentParser(description="Backfill country_code and country_name for existing customers.")
    parser.add_argument("--dry-run", action="store_true", help="Preview counts without writing to Firestore.")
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
        summary = backfill_customer_countries(db.client, dry_run=args.dry_run)
        mode = "DRY RUN" if args.dry_run else "LIVE"
        print(
            f"[{mode}] total={summary['total']} updated={summary['updated']} "
            f"skipped={summary['skipped']} failed={summary['failed']}"
        )


if __name__ == "__main__":
    main()
