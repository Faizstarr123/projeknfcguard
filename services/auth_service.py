"""services/auth_service.py - Password hashing and login checking."""

import logging
import re

import bcrypt

import database

logger = logging.getLogger("nfcguard.auth")

MIN_PASSWORD_LENGTH = 8
_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")


def hash_password(plain_password: str) -> str:
    """Turn a plain password into a safe bcrypt hash (60 characters)."""
    hashed = bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """Return True if the typed password matches the stored hash."""
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"), stored_hash.encode("utf-8")
        )
    except (ValueError, AttributeError):
        # Happens when the stored value is not a real bcrypt hash (e.g. DEMO_HASH)
        return False


def is_valid_username(username: str) -> bool:
    """Usernames: 3-50 characters, letters, numbers, dot, dash, underscore."""
    return bool(_USERNAME_PATTERN.match(username or ""))


def authenticate(username: str, password: str) -> dict | None:
    """
    Check the username and password.
    Returns {"lecturer_id", "lecturer_name"} if correct, otherwise None.
    """
    username = (username or "").strip()
    if not is_valid_username(username) or not password:
        return None

    lecturer = database.fetch_one(
        "SELECT lecturer_id, lecturer_name, password_hash "
        "FROM lecturers WHERE username = %s",
        (username,),
    )
    if lecturer is None:
        return None

    if not verify_password(password, lecturer["password_hash"]):
        logger.warning("Failed login for username '%s'", username)
        return None

    return {
        "lecturer_id": lecturer["lecturer_id"],
        "lecturer_name": lecturer["lecturer_name"],
    }


def set_lecturer_password(username: str, new_password: str) -> bool:
    """Replace a lecturer's password with a new bcrypt hash."""
    if len(new_password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
        )
    rows, _ = database.execute(
        "UPDATE lecturers SET password_hash = %s WHERE username = %s",
        (hash_password(new_password), username),
    )
    return rows > 0