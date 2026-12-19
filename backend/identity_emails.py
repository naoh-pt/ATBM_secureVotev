import hashlib
import hmac
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import ApiError


ENCRYPTION_KEY_NAME = "identity-emails.key"
LOOKUP_KEY_NAME = "identity-email-lookup.key"
KEY_NAMES = (ENCRYPTION_KEY_NAME, LOOKUP_KEY_NAME)
ACTOR_PREFIX = "identity-email:v1:"
SUBJECT_PREFIX = "eligibility-email:v1:"


def email_unavailable():
    return ApiError(503, "identity_email_unavailable", "Dịch vụ email định danh đang tạm thời gián đoạn.")


def raw_key(storage, filename: str) -> bytes:
    try:
        value = (storage.key_path / filename).read_bytes()
    except OSError as error:
        raise email_unavailable() from error
    if len(value) != 32:
        raise email_unavailable()
    return value


def checked_key(storage, filename: str) -> bytes:
    value = raw_key(storage, filename)
    fingerprint = storage.identity_email_fingerprints.get(filename)
    if fingerprint is None or not hmac.compare_digest(fingerprint, hashlib.sha256(value).digest()):
        raise email_unavailable()
    return value


def digest_email(key: bytes, email: str) -> str:
    return hmac.new(key, b"secure-vote-email-lookup-v1\0" + email.encode(), hashlib.sha256).hexdigest()


def lookup_email_key(storage, email: str) -> str:
    return digest_email(checked_key(storage, LOOKUP_KEY_NAME), email.strip().lower())


def email_context(email_key: str) -> bytes:
    return f"secure-vote-identity-email-v1:{email_key}".encode()


def insert_email(connection, cipher: AESGCM, email_key: str, email: str):
    nonce = secrets.token_bytes(12)
    envelope = nonce + cipher.encrypt(nonce, email.encode(), email_context(email_key))
    connection.execute("INSERT OR IGNORE INTO identity_emails VALUES (?,?)", (email_key, envelope))


def remember_email(storage, connection, email: str) -> str:
    email = email.strip().lower()
    email_key = lookup_email_key(storage, email)
    cipher = AESGCM(checked_key(storage, ENCRYPTION_KEY_NAME))
    existing = connection.execute("SELECT email_envelope FROM identity_emails WHERE email_key=?", (email_key,)).fetchone()
    if existing is None:
        insert_email(connection, cipher, email_key, email)
    elif decrypt_email(cipher, email_key, existing["email_envelope"]) != email:
        raise email_unavailable()
    return email_key


def decrypt_email(cipher: AESGCM, email_key: str, envelope: bytes) -> str:
    try:
        return cipher.decrypt(envelope[:12], envelope[12:], email_context(email_key)).decode()
    except (InvalidTag, ValueError) as error:
        raise email_unavailable() from error


def read_email(storage, connection, email_key: str) -> str:
    row = connection.execute("SELECT email_envelope FROM identity_emails WHERE email_key=?", (email_key,)).fetchone()
    if row is None:
        raise email_unavailable()
    return decrypt_email(AESGCM(checked_key(storage, ENCRYPTION_KEY_NAME)), email_key, row["email_envelope"])


def email_actor(email_key: str) -> str:
    return ACTOR_PREFIX + email_key


def eligibility_subject(election_id: str, email_key: str) -> str:
    return f"{SUBJECT_PREFIX}{election_id}:{email_key}"


def render_audit_email(value: str, resolve_email) -> str:
    if value.startswith(ACTOR_PREFIX):
        return resolve_email(value.removeprefix(ACTOR_PREFIX))
    if value.startswith(SUBJECT_PREFIX):
        election_id, _, email_key = value.removeprefix(SUBJECT_PREFIX).rpartition(":")
        return f"{election_id}:{resolve_email(email_key)}"
    return value


def initialize_identity_emails(storage, connection) -> bool:
    old_users = any(column["name"] == "email" for column in connection.execute("PRAGMA table_info(users)"))
    old_roster = any(column["name"] == "email" for column in connection.execute("PRAGMA table_info(eligibility)"))
    if old_users != old_roster:
        raise RuntimeError("Inconsistent identity email schema")
    sample = connection.execute("SELECT email_key,email_envelope FROM identity_emails LIMIT 1").fetchone()
    storage.identity_email_fingerprints = {}
    if sample is None:
        if not old_users and connection.execute("SELECT 1 FROM users UNION ALL SELECT 1 FROM eligibility LIMIT 1").fetchone():
            return False
        for filename in KEY_NAMES:
            path = storage.key_path / filename
            if not path.exists():
                storage.write_private_file(path, secrets.token_bytes(32))
    try:
        encryption_key, lookup_key = (raw_key(storage, filename) for filename in KEY_NAMES)
        cipher = AESGCM(encryption_key)
        if sample is not None:
            sample_email = decrypt_email(cipher, sample["email_key"], sample["email_envelope"])
            if not hmac.compare_digest(sample["email_key"], digest_email(lookup_key, sample_email)):
                raise email_unavailable()
    except ApiError as error:
        if old_users:
            raise RuntimeError("Identity email keys are unavailable for migration") from error
        return False
    storage.identity_email_fingerprints = {
        filename: hashlib.sha256(key).digest() for filename, key in zip(KEY_NAMES, (encryption_key, lookup_key))
    }
    if old_users:
        migrate_identity_emails(connection, cipher, lookup_key)
    return old_users


def migrate_identity_emails(connection, cipher: AESGCM, lookup_key: bytes):
    refs = {}

    def remember_legacy(email: str) -> str:
        if email not in refs:
            key = digest_email(lookup_key, email)
            insert_email(connection, cipher, key, email)
            refs[email] = key
        return refs[email]

    addresses = connection.execute("SELECT email FROM users UNION SELECT email FROM eligibility").fetchall()
    changes = [(remember_legacy(row["email"]), row["email"]) for row in addresses]
    for table in ("users", "eligibility"):
        connection.execute(f"ALTER TABLE {table} RENAME COLUMN email TO email_key")
        connection.executemany(f"UPDATE {table} SET email_key=? WHERE email_key=?", changes)

    events = connection.execute("SELECT id,actor,action,subject FROM audit").fetchall()
    for row in events:
        actor, subject = row["actor"], row["subject"]
        if actor in refs or "@" in actor:
            actor = email_actor(remember_legacy(actor))
        if row["action"].startswith("eligibility."):
            election_id, separator, address = subject.partition(":")
            if separator and address:
                subject = eligibility_subject(election_id, remember_legacy(address))
        if actor != row["actor"] or subject != row["subject"]:
            connection.execute("UPDATE audit SET actor=?,subject=? WHERE id=?", (actor, subject, row["id"]))
