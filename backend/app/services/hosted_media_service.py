import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from app.core.config import FIREBASE_STORAGE_BUCKET, HOSTED_FILE_TTL_DAYS
from app.db.firebase import db

logger = logging.getLogger(__name__)

HOSTED_EXTENSIONS = {".zip", ".exe"}
_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]")
_LOCAL_HOSTED_DIR = Path("/tmp/tutorsolve_hosted_media")


class HostedFileExpiredError(Exception):
    """Raised when a hosted download link has passed its retention window."""


def _sanitize_filename(filename: str) -> str:
    base = os.path.basename((filename or "file").strip())
    safe = _SAFE_NAME_RE.sub("_", base).strip("._")
    return safe or "attachment.zip"


def _safe_hosted_mime(filename: str) -> str:
    _, ext = os.path.splitext((filename or "").strip().lower())
    if ext == ".zip":
        return "application/zip"
    return "application/octet-stream"


def _parse_utc(value) -> Optional[datetime]:
    if value is None:
        return None
    try:
        dt = value if hasattr(value, "tzinfo") else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def is_hosted_archive(filename: Optional[str]) -> bool:
    if not filename:
        return False
    _, ext = os.path.splitext(filename.strip().lower())
    return ext in HOSTED_EXTENSIONS


class HostedMediaService:
    """Stores and retrieves .zip/.exe files via durable Firebase Storage (local temp only when unconfigured in dev/test)."""

    @staticmethod
    def save_hosted_file(file_bytes: bytes, filename: str, mime_type: str | None = None) -> dict:
        file_id = uuid.uuid4().hex
        safe_name = _sanitize_filename(filename)
        # Never trust caller-supplied MIME types (prevents HTML/SVG serving via hosted URL)
        resolved_mime = _safe_hosted_mime(safe_name)
        storage_path = f"hosted_media/{file_id}/{safe_name}"
        backend = "local"

        configured_bucket = (os.environ.get("FIREBASE_STORAGE_BUCKET") or FIREBASE_STORAGE_BUCKET or "").strip() or None
        if configured_bucket:
            from firebase_admin import storage

            bucket = storage.bucket(configured_bucket)
            blob = bucket.blob(storage_path)
            blob.upload_from_string(file_bytes, content_type=resolved_mime)
            backend = "firebase_storage"
        else:
            allow_local = os.environ.get("ALLOW_LOCAL_HOSTED_MEDIA", "").strip().lower() in ("1", "true", "yes")
            is_dev_or_test = os.environ.get("FLASK_ENV", "").strip().lower() == "development"
            try:
                from flask import current_app, has_app_context
                if has_app_context() and (current_app.testing or current_app.debug):
                    is_dev_or_test = True
            except Exception:
                pass

            try:
                from firebase_admin import storage

                bucket = storage.bucket()
                if bucket and getattr(bucket, "name", None):
                    blob = bucket.blob(storage_path)
                    blob.upload_from_string(file_bytes, content_type=resolved_mime)
                    backend = "firebase_storage"
            except Exception as exc:
                if not (allow_local or is_dev_or_test):
                    raise RuntimeError(
                        "FIREBASE_STORAGE_BUCKET is required for hosted file uploads outside development."
                    ) from exc
                logger.warning("Firebase Storage not configured; using local dev hosted store: %s", exc)

            if backend != "firebase_storage" and not (allow_local or is_dev_or_test):
                raise RuntimeError(
                    "FIREBASE_STORAGE_BUCKET is required for hosted file uploads outside development."
                )

        if backend == "local":
            dest_dir = _LOCAL_HOSTED_DIR / file_id
            dest_dir.mkdir(parents=True, exist_ok=True)
            (dest_dir / safe_name).write_bytes(file_bytes)

        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(days=HOSTED_FILE_TTL_DAYS)
        meta = {
            "id": file_id,
            "filename": safe_name,
            "mime_type": resolved_mime,
            "size_bytes": len(file_bytes),
            "storage_path": storage_path,
            "backend": backend,
            "created_at": now,
            "expires_at": expires_at,
        }
        if db.client:
            db.client.collection("hosted_files").document(file_id).set(meta)

        return {
            "id": file_id,
            "filename": safe_name,
            "mime_type": resolved_mime,
            "size_bytes": len(file_bytes),
            "url_path": f"/api/media/hosted/{file_id}/{safe_name}",
            "expires_at": expires_at.isoformat(),
        }

    @staticmethod
    def get_hosted_file(file_id: str) -> Optional[tuple[bytes, str, str]]:
        if not db.client:
            return None
        doc = db.client.collection("hosted_files").document(file_id).get()
        if not doc.exists:
            return None
        meta = doc.to_dict() or {}

        # Enforce server-side retention expiry (matches HOSTED_FILE_TTL_DAYS / 30d default)
        now = datetime.now(timezone.utc)
        expires_at = _parse_utc(meta.get("expires_at"))
        created_at = _parse_utc(meta.get("created_at"))
        if expires_at and now > expires_at:
            raise HostedFileExpiredError("This download link has expired.")
        if not expires_at and created_at and now > (created_at + timedelta(days=HOSTED_FILE_TTL_DAYS)):
            raise HostedFileExpiredError("This download link has expired.")

        safe_name = _sanitize_filename(meta.get("filename") or "file")
        mime_type = _safe_hosted_mime(safe_name)
        backend = meta.get("backend") or "local"

        if backend == "firebase_storage":
            try:
                from firebase_admin import storage

                configured_bucket = (os.environ.get("FIREBASE_STORAGE_BUCKET") or FIREBASE_STORAGE_BUCKET or "").strip() or None
                bucket = storage.bucket(configured_bucket) if configured_bucket else storage.bucket()
                storage_path = meta.get("storage_path") or f"hosted_media/{file_id}/{safe_name}"
                if not str(storage_path).startswith("hosted_media/") or ".." in str(storage_path):
                    logger.warning("Rejected invalid hosted storage_path for %s", file_id)
                    return None
                blob = bucket.blob(storage_path)
                if blob.exists():
                    return blob.download_as_bytes(), mime_type, safe_name
            except Exception as exc:
                logger.warning("Failed downloading hosted file %s from Firebase Storage: %s", file_id, exc)
                return None

        base_dir = _LOCAL_HOSTED_DIR.resolve()
        local_path = (base_dir / file_id / safe_name).resolve()
        if not str(local_path).startswith(str(base_dir) + os.sep):
            logger.warning("Rejected path traversal attempt for hosted file %s", file_id)
            return None
        if local_path.exists():
            return local_path.read_bytes(), mime_type, safe_name
        return None
