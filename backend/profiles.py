import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import ApiError, PORTRAIT_PRESENCE, compact_json, email_address
from .identity_emails import read_email


VOTER_DETAILS = ("phone", "birth_date", "affiliation")
CANDIDATE_CONTACTS = ("contact_email", "contact_phone")
PROFILE_ENVELOPE = "(SELECT envelope FROM voter_profiles p WHERE p.user_id=u.id) AS profile_envelope"
USER_SELECT = f"SELECT u.*, {PORTRAIT_PRESENCE}, {PROFILE_ENVELOPE} FROM users u"


def formatted_phone(value: str | None) -> str | None:
    if not value:
        return None
    digits = sum(character in "0123456789" for character in value)
    if not 7 <= digits <= 15 or len(value) > 32 or re.fullmatch(r"\+?[0-9 ().-]+", value) is None:
        raise ApiError(422, "invalid_phone", "Số điện thoại cần có từ 7 đến 15 chữ số, có thể kèm dấu + và dấu phân cách.")
    return value


def validate_birth_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        birthday = date.fromisoformat(value)
    except ValueError as error:
        raise ApiError(422, "invalid_birth_date", "Ngày sinh cần có định dạng YYYY-MM-DD.") from error
    if value != birthday.isoformat():
        raise ApiError(422, "invalid_birth_date", "Ngày sinh cần có định dạng YYYY-MM-DD.")
    if birthday > datetime.now(timezone(timedelta(hours=7))).date():
        raise ApiError(422, "invalid_birth_date", "Ngày sinh không được sau ngày hiện tại.")
    return value


def private_values(model, fields):
    return {key: value or None for key, value in model.model_dump(include=set(fields), exclude_unset=True).items()}


def profile_unavailable():
    return ApiError(503, "profile_unavailable", "Hồ sơ riêng đang tạm thời không truy cập được.")


def profile_cipher(storage) -> AESGCM:
    try:
        key = storage.profile_key_path.read_bytes()
    except OSError as error:
        raise profile_unavailable() from error
    if len(key) != 32:
        raise profile_unavailable()
    return AESGCM(key)


def voter_context(user_id: str) -> bytes:
    return f"secure-vote-profile-v1:voter:{user_id}".encode()


def candidate_context(election_id: str, candidate_id: str) -> bytes:
    return f"secure-vote-profile-v1:candidate:{election_id}:{candidate_id}".encode()


def seal(cipher: AESGCM, context: bytes, values: dict) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + cipher.encrypt(nonce, compact_json(values).encode(), context)


def open_profile(cipher: AESGCM, context: bytes, envelope: bytes) -> dict:
    try:
        values = json.loads(cipher.decrypt(envelope[:12], envelope[12:], context))
    except (InvalidTag, ValueError) as error:
        raise profile_unavailable() from error
    if not isinstance(values, dict):
        raise profile_unavailable()
    return values


def write_voter_fields(connection, user_id: str, protected: bytes):
    connection.execute(
        "INSERT INTO voter_profiles VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET envelope=excluded.envelope",
        (user_id, protected),
    )
    connection.execute("UPDATE users SET full_name='' WHERE id=? AND full_name<>''", (user_id,))


def store_voter_profile(storage, connection, user_id: str, values: dict):
    updates = {field: values[field] or None for field in VOTER_DETAILS if field in values}
    if values.get("full_name"):
        updates["full_name"] = values["full_name"]
    if "phone" in updates:
        updates["phone"] = formatted_phone(updates["phone"])
    if "birth_date" in updates:
        updates["birth_date"] = validate_birth_date(updates["birth_date"])
    row = connection.execute(
        "SELECT u.full_name,p.envelope FROM users u LEFT JOIN voter_profiles p ON p.user_id=u.id WHERE u.id=?", (user_id,)
    ).fetchone()
    cipher = profile_cipher(storage)
    context = voter_context(user_id)
    previous = open_profile(cipher, context, row["envelope"]) if row["envelope"] is not None else {"full_name": row["full_name"]}
    write_voter_fields(connection, user_id, seal(cipher, context, {**previous, **updates}))


def migrate_legacy_profiles(storage, connection):
    rows = connection.execute(
        "SELECT u.id,u.full_name,p.envelope FROM users u LEFT JOIN voter_profiles p ON p.user_id=u.id WHERE u.full_name<>''"
    ).fetchall()
    if not rows:
        return
    try:
        cipher = profile_cipher(storage)
    except ApiError:
        return
    for row in rows:
        context = voter_context(row["id"])
        if row["envelope"] is not None:
            try:
                values = open_profile(cipher, context, row["envelope"])
            except ApiError:
                continue
            if values.get("full_name"):
                connection.execute("UPDATE users SET full_name='' WHERE id=?", (row["id"],))
                continue
        else:
            values = {}
        values["full_name"] = row["full_name"]
        write_voter_fields(connection, row["id"], seal(cipher, context, values))


def voter_fields(storage, row, user_id: str) -> dict:
    if row["profile_envelope"] is None:
        return {"full_name": row["full_name"]}
    return open_profile(profile_cipher(storage), voter_context(user_id), row["profile_envelope"])


def voter_name(storage, row, user_id: str | None) -> str | None:
    if user_id is None:
        return None
    try:
        return voter_fields(storage, row, user_id).get("full_name") or "Tài khoản"
    except ApiError:
        # The display name is optional for authorization and device recovery.
        return row["full_name"] or "Tài khoản"


def user_info(storage, connection, user) -> dict:
    return {**{key: user[key] for key in ("id", "role", "status")},
            "email": read_email(storage, connection, user["email_key"]),
            "full_name": voter_name(storage, user, user["id"]), "has_portrait": bool(user["has_portrait"])}


def voter_profile_response(storage, connection, user) -> dict:
    values = voter_fields(storage, user, user["id"])
    return {**{key: user[key] for key in ("id", "role", "status")},
            "email": read_email(storage, connection, user["email_key"]),
            "full_name": values.get("full_name") or "Tài khoản", "has_portrait": bool(user["has_portrait"]),
            **{field: values.get(field) for field in VOTER_DETAILS}}


def candidate_contact(storage, connection, election_id: str, candidate_id: str) -> dict:
    record = connection.execute(
        "SELECT envelope FROM candidate_contacts WHERE election_id=? AND candidate_id=?", (election_id, candidate_id)
    ).fetchone()
    values = {} if record is None else open_profile(profile_cipher(storage), candidate_context(election_id, candidate_id), record["envelope"])
    return {field: values.get(field) for field in CANDIDATE_CONTACTS}


def store_candidate_contacts(storage, connection, election_id: str, contacts: dict[str, dict]):
    for candidate_id, update in contacts.items():
        values = {**candidate_contact(storage, connection, election_id, candidate_id), **update}
        if any(values.values()):
            envelope = seal(profile_cipher(storage), candidate_context(election_id, candidate_id), values)
            connection.execute(
                "INSERT INTO candidate_contacts VALUES (?,?,?) ON CONFLICT(election_id,candidate_id) DO UPDATE SET envelope=excluded.envelope",
                (election_id, candidate_id, envelope),
            )
        else:
            connection.execute("DELETE FROM candidate_contacts WHERE election_id=? AND candidate_id=?", (election_id, candidate_id))


def validate_candidate_contact(values: dict) -> dict:
    if values.get("contact_email"):
        values["contact_email"] = email_address(values["contact_email"])
    if "contact_phone" in values:
        values["contact_phone"] = formatted_phone(values["contact_phone"])
    return values
