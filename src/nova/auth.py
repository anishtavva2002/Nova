"""Local password authentication and short-lived in-process sessions.

Credentials are stored as PBKDF2-HMAC-SHA256 verifiers, never plaintext.
Authentication is deliberately separate from capability authorization.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import tempfile
import time
from pathlib import Path


class AuthenticationError(PermissionError):
    """Raised when an operation requires an authenticated session."""


class AuthenticationManager:
    """Local password verifier with expiring sessions and persistent lockout."""

    ALGORITHM = "pbkdf2_sha256"
    ITERATIONS = 600_000
    SALT_BYTES = 32
    MIN_PASSWORD_LENGTH = 12

    def __init__(
        self,
        credential_path: str | Path,
        *,
        session_ttl_seconds: int = 900,
        max_attempts: int = 5,
        lockout_seconds: int = 60,
    ) -> None:
        self.credential_path = Path(credential_path).expanduser()
        self.session_ttl_seconds = max(60, int(session_ttl_seconds))
        self.max_attempts = max(1, int(max_attempts))
        self.lockout_seconds = max(1, int(lockout_seconds))
        self._session_expires_at = 0.0
        self.lockout_path = self.credential_path.with_name(
            self.credential_path.name + ".lockout.sqlite3"
        )

    @property
    def is_configured(self) -> bool:
        return self.credential_path.is_file()

    @property
    def is_authenticated(self) -> bool:
        if self._session_expires_at <= time.monotonic():
            self._session_expires_at = 0.0
            return False
        return True

    def enroll(self, password: str, confirmation: str) -> None:
        if self.is_configured:
            raise AuthenticationError("Authentication is already configured.")
        if (not isinstance(password, str) or not isinstance(confirmation, str)
                or len(password) < self.MIN_PASSWORD_LENGTH):
            raise ValueError(
                f"Password must contain at least {self.MIN_PASSWORD_LENGTH} characters."
            )
        if not hmac.compare_digest(password, confirmation):
            raise ValueError("Password confirmation does not match.")
        salt = secrets.token_bytes(self.SALT_BYTES)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, self.ITERATIONS
        )
        payload = {
            "algorithm": self.ALGORITHM,
            "iterations": self.ITERATIONS,
            "salt": salt.hex(),
            "digest": digest.hex(),
        }
        self.credential_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(
            prefix=".nova-auth-", dir=str(self.credential_path.parent)
        )
        try:
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.credential_path)
            try:
                os.chmod(self.credential_path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        self._session_expires_at = time.monotonic() + self.session_ttl_seconds

    def authenticate(self, password: str) -> bool:
        """Verify a password with persistent, cross-process lockout accounting."""
        if not isinstance(password, str):
            return False
        if not self.is_configured:
            raise AuthenticationError("Set up Nova authentication before protected actions.")
        self.lockout_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with sqlite3.connect(self.lockout_path, timeout=10.0) as db:
                db.execute("PRAGMA busy_timeout=10000")
                db.execute("BEGIN IMMEDIATE")
                db.execute("""
                    CREATE TABLE IF NOT EXISTS auth_lockout (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        failed_attempts INTEGER NOT NULL DEFAULT 0,
                        locked_until REAL NOT NULL DEFAULT 0
                    )
                """)
                db.execute("INSERT OR IGNORE INTO auth_lockout(singleton) VALUES(1)")
                try:
                    os.chmod(self.lockout_path, 0o600)
                except OSError:
                    pass
                state = db.execute(
                    "SELECT failed_attempts, locked_until FROM auth_lockout WHERE singleton=1"
                ).fetchone()
                now = time.time()
                if float(state[1]) > now:
                    raise AuthenticationError(
                        "Authentication temporarily locked. Try again later."
                    )
                try:
                    payload = json.loads(
                        self.credential_path.read_text(encoding="utf-8")
                    )
                    if payload.get("algorithm") != self.ALGORITHM:
                        raise ValueError("Unsupported credential format.")
                    iterations = int(payload["iterations"])
                    if iterations < 100_000 or iterations > 2_000_000:
                        raise ValueError("Invalid credential work factor.")
                    salt = bytes.fromhex(payload["salt"])
                    expected = bytes.fromhex(payload["digest"])
                    actual = hashlib.pbkdf2_hmac(
                        "sha256", password.encode("utf-8"), salt, iterations
                    )
                    valid = hmac.compare_digest(actual, expected)
                except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                    raise AuthenticationError(
                        "Stored authentication data is invalid."
                    ) from exc
                if not valid:
                    attempts = int(state[0]) + 1
                    locked_until = 0.0
                    if attempts >= self.max_attempts:
                        attempts = 0
                        locked_until = now + self.lockout_seconds
                    db.execute(
                        "UPDATE auth_lockout SET failed_attempts=?, locked_until=? WHERE singleton=1",
                        (attempts, locked_until),
                    )
                    db.commit()
                    self._session_expires_at = 0.0
                    return False
                db.execute(
                    "UPDATE auth_lockout SET failed_attempts=0, locked_until=0 WHERE singleton=1"
                )
                db.commit()
        except AuthenticationError:
            raise
        except sqlite3.Error as exc:
            raise AuthenticationError(
                "Authentication lockout state is unavailable; protected actions are blocked."
            ) from exc
        self._session_expires_at = time.monotonic() + self.session_ttl_seconds
        return True
    def require_authenticated(self) -> None:
        if not self.is_authenticated:
            raise AuthenticationError("Authenticate with 'auth login' before this action.")

    def logout(self) -> None:
        self._session_expires_at = 0.0
