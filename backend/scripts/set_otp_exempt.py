import argparse
import os
import sys

# Ensure `backend/` is importable when invoked directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def update_user_otp_exempt(db_client, email: str, enabled: bool) -> bool:
    """Toggle otp_exempt for a specific user (e.g., Play Store Reviewer demo account)."""
    from app.core.audit import log_audit_event

    docs = list(db_client.collection("users").where("email", "==", email).limit(1).stream())
    if not docs:
        return False

    user_doc = docs[0]
    db_client.collection("users").document(user_doc.id).update({"otp_exempt": bool(enabled)})
    log_audit_event(
        user_id="cli",
        action="OTP_EXEMPT_UPDATED",
        entity_type="USER",
        entity_id=user_doc.id,
        ip_address="cli",
        details={"email": email, "otp_exempt": bool(enabled)},
    )
    return True


def main():
    from dotenv import load_dotenv
    load_dotenv()

    parser = argparse.ArgumentParser(description="Enable or disable New-IP OTP exemption for a demo/reviewer user.")
    parser.add_argument("--email", required=True, help="Target user email address")
    parser.add_argument("--database", help="Explicit Firestore database ID (overrides FIRESTORE_DATABASE_ID).")
    parser.add_argument(
        "--allow-default-db",
        action="store_true",
        help="Required confirmation when targeting the (default) Firestore database.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--enable", action="store_true", help="Exempt user from New-IP Admin OTP")
    group.add_argument("--disable", action="store_true", help="Enforce New-IP Admin OTP for user")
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
        ok = update_user_otp_exempt(db.client, args.email, enabled=args.enable)
        if not ok:
            print(f"User not found: {args.email}", file=sys.stderr)
            sys.exit(1)
        state = "enabled" if args.enable else "disabled"
        print(f"otp_exempt {state} for {args.email}")


if __name__ == "__main__":
    main()
