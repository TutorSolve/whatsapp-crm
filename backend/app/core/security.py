import bcrypt
import jwt
from datetime import datetime, timedelta, timezone
from app.core.config import SECRET_KEY

def hash_password(password: str) -> str:
    """Hashes a password using bcrypt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifies a plain password against a hashed password."""
    return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))

def create_access_token(
    user_id: str,
    role: str,
    expires_delta: timedelta = None,
    token_version: int = 0,
) -> str:
    """Generates a JWT access token bound to the user's current token_version."""
    to_encode = {"sub": user_id, "role": role, "type": "access", "tv": token_version}
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=15) # 15 minutes default

    to_encode.update({"exp": expire})

    return jwt.encode(to_encode, SECRET_KEY, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    """Decode and strictly validate an access JWT (rejects refresh/reset tokens)."""
    payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    if payload.get("type") != "access" or not payload.get("sub"):
        raise jwt.InvalidTokenError("Not an access token")
    return payload

def create_refresh_token(user_id: str, remember_me: bool = False, token_version: int = 0) -> str:
    """
    Generates a JWT refresh token. Embeds token_version so that bumping the
    user's stored version (e.g. on password reset) invalidates every refresh
    token issued before that point, even though JWTs can't be revoked directly.
    """
    to_encode = {"sub": user_id, "type": "refresh", "tv": token_version}
    if remember_me:
        expire = datetime.now(timezone.utc) + timedelta(days=7) # 7 days
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=1) # 1 day

    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm="HS256")

def create_password_reset_token(user_id: str) -> str:
    """Generates a short-lived, single-purpose JWT for the forgot-password flow."""
    expire = datetime.now(timezone.utc) + timedelta(minutes=30)
    to_encode = {"sub": user_id, "purpose": "password_reset", "exp": expire}
    return jwt.encode(to_encode, SECRET_KEY, algorithm="HS256")

def decode_password_reset_token(token: str) -> str:
    """
    Returns the user id encoded in a password-reset token.
    Raises jwt.ExpiredSignatureError / jwt.InvalidTokenError, same as jwt.decode,
    so callers can handle both with the usual except clauses. The "purpose" claim
    stops a normal access token cookie from being replayed here to reset a password.
    """
    payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    if payload.get("purpose") != "password_reset":
        raise jwt.InvalidTokenError("Not a password reset token")
    return payload["sub"]

from cryptography.fernet import Fernet
import hashlib
import hmac
from app.core.config import ENCRYPTION_KEY, SECRET_KEY

_cipher_suite = Fernet(ENCRYPTION_KEY.encode('utf-8') if isinstance(ENCRYPTION_KEY, str) else ENCRYPTION_KEY)


def encrypt_secret(value: str) -> str:
    """Encrypts a UTF-8 string using Fernet symmetric encryption."""
    if getattr(value, "strip", None) is None or not isinstance(value, str):
        raise ValueError("Value must be a valid string")
    if not value.strip():
        raise ValueError("Value cannot be empty")
    return _cipher_suite.encrypt(value.encode('utf-8')).decode('utf-8')


def decrypt_secret(encrypted_value: str) -> str:
    """Decrypts a Fernet-encrypted string."""
    from cryptography.fernet import InvalidToken
    try:
        return _cipher_suite.decrypt(encrypted_value.encode('utf-8')).decode('utf-8')
    except InvalidToken:
        raise ValueError("Invalid or corrupted encryption token")


def encrypt_phone(phone: str) -> str:
    """Encrypts a phone number using AES-256 (Fernet)."""
    try:
        return encrypt_secret(phone)
    except ValueError as exc:
        raise ValueError(str(exc).replace("Value", "Phone number")) from exc


def decrypt_phone(encrypted_phone: str) -> str:
    """Decrypts a phone number."""
    return decrypt_secret(encrypted_phone)


def hash_otp(session_id: str, otp_code: str) -> str:
    """Compute keyed HMAC-SHA256 hash of an OTP bound to its session_id."""
    msg = f"{session_id}:{otp_code}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_otp_hash(session_id: str, otp_code: str, expected_hash: str) -> bool:
    """Constant-time verification of an OTP against its stored HMAC-SHA256 hash."""
    if not otp_code or not expected_hash:
        return False
    return hmac.compare_digest(hash_otp(session_id, otp_code), expected_hash)


def hash_approval_secret(secret: str) -> str:
    """Compute SHA-256 hash of a client approval_secret for polling verification."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()

def hash_phone(phone: str) -> str:
    """Generates a deterministic SHA-256 hash of a phone number for database lookups."""
    if getattr(phone, "strip", None) is None or not isinstance(phone, str):
        raise ValueError("Phone number must be a valid string")
    if not phone.strip():
        raise ValueError("Phone number cannot be empty")
    return hashlib.sha256(phone.encode('utf-8')).hexdigest()

RESET_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_short_reset_code() -> str:
    """Generate a compact 8-character single-use reset code formatted as XXXX-XXXX."""
    import secrets
    chars = [secrets.choice(RESET_CODE_ALPHABET) for _ in range(8)]
    return f"{''.join(chars[:4])}-{''.join(chars[4:])}"


def normalize_short_reset_code(raw_code: str | None) -> str:
    """Strip whitespace/hyphens and uppercase a manual reset code."""
    import re
    return re.sub(r"[^A-Z0-9]", "", (raw_code or "").upper())


def hash_reset_code(raw_code: str) -> str:
    """Compute keyed HMAC-SHA256 hash of a normalized reset code."""
    normalized = normalize_short_reset_code(raw_code)
    msg = f"reset:{normalized}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def generate_masked_id() -> str:
    """
    Generates a random 7-character agent-facing code (e.g. "ABF3030") for a new customer.
    Deliberately takes no phone-derived input so phone numbers remain unguessable.
    """
    import secrets
    import string

    letters = "".join(secrets.choice(string.ascii_uppercase) for _ in range(3))
    digits = "".join(secrets.choice(string.digits) for _ in range(4))
    return f"{letters}{digits}"


def generate_unique_masked_id(customers_ref, transaction=None, max_attempts: int = 10) -> str:
    """Generate a masked_id guaranteed not to collide with existing customer records."""
    for _ in range(max_attempts):
        candidate = generate_masked_id()
        query = customers_ref.where("masked_id", "==", candidate).limit(1)
        existing = list(query.stream(transaction=transaction) if transaction is not None else query.stream())
        if not existing:
            return candidate
    raise RuntimeError(f"Failed to generate a unique masked_id after {max_attempts} attempts")
