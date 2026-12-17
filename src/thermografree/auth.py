"""Password hashing for the local web panel."""

import base64
import hashlib
import hmac
import os
import sys

ITERATIONS = 250_000


def password_hash(password: str) -> str:
    if len(password) < 12:
        raise ValueError("panel password must contain at least 12 characters")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    encoded_salt = base64.urlsafe_b64encode(salt).decode()
    encoded_digest = base64.urlsafe_b64encode(digest).decode()
    return f"pbkdf2_sha256${ITERATIONS}${encoded_salt}${encoded_digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, digest = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256" or int(rounds) != ITERATIONS:
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), base64.urlsafe_b64decode(salt), ITERATIONS
        )
        return hmac.compare_digest(candidate, base64.urlsafe_b64decode(digest))
    except (ValueError, TypeError):
        return False


def main() -> None:
    print(password_hash(sys.stdin.read()))


if __name__ == "__main__":
    main()
