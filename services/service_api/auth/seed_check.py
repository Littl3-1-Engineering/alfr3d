"""Startup warning for installs created before the seeded account was removed.

Until December 2026 setup/createTables.sql put one admin account, with the same password hash, in
every new database, and that hash is still in the public git history. New databases have no such
account, but an existing one keeps it until its password is changed. It is only reported, not
reset: clearing it would lock out whoever is using it.
"""

import hashlib
import logging

logger = logging.getLogger("ApiLog")

# SHA-256 of the published hash string, so the string itself isn't repeated here.
_SEEDED_HASH_FINGERPRINT = (
    "da75a366ff02150603ebe174b1fdeff96e63e42d320dd1133af43b484586c888"  # pragma: allowlist secret
)


def warn_if_seeded_password(db_connection):
    """Logs a warning and returns the usernames still on the published password."""
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute("SELECT username, password_hash FROM user WHERE password_hash <> ''")
        exposed = [
            username
            for username, password_hash in cursor.fetchall()
            if hashlib.sha256(password_hash.strip("'").encode()).hexdigest()
            == _SEEDED_HASH_FINGERPRINT
        ]
    for username in exposed:
        logger.warning(
            f"SECURITY: '{username}' still has the password published in ALFR3D's git history. "
            "Change it now from the Profile page or with setup/reset_owner_password.py."
        )
    return exposed
