import hmac
import re
import secrets

from .common import ApiError, audit, now
from .crypto import token_hash
from .identity_emails import LOOKUP_KEY_NAME, checked_key


ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 8
HASH_PREFIX = "v2:"


def activation_hash(storage, user_id: str, code: str) -> str:
    context = f"secure-vote-device-enrollment-v2\0{user_id}\0{code}".encode()
    return HASH_PREFIX + hmac.digest(checked_key(storage, LOOKUP_KEY_NAME), context, "sha256").hex()


def matches_activation_code(storage, user_id: str, code: str, expected_hash: str) -> bool:
    compact = re.sub(r"[\s-]", "", code)
    if expected_hash.startswith(HASH_PREFIX):
        if len(compact) != CODE_LENGTH or not compact.isascii():
            return False
        compact = compact.upper()
        return all(character in ALPHABET for character in compact) and hmac.compare_digest(
            expected_hash, activation_hash(storage, user_id, compact),
        )
    if hmac.compare_digest(expected_hash, token_hash(code)):
        return True
    if len(compact) != 12 or not compact.isascii():
        return False
    compact = compact.upper()
    if any(character not in ALPHABET for character in compact):
        return False
    grouped = "-".join(compact[index:index + 4] for index in range(0, 12, 4))
    return hmac.compare_digest(expected_hash, token_hash(grouped))


def activate_device_with_code(storage, connection, user_id: str) -> str:
    code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    moment = now()
    connection.execute("UPDATE devices SET revoked=? WHERE user_id=? AND revoked IS NULL", (moment, user_id))
    connection.execute("DELETE FROM challenges WHERE user_id=?", (user_id,))
    connection.execute("DELETE FROM device_login_grants WHERE device_id IN (SELECT id FROM devices WHERE user_id=?)",
                       (user_id,))
    connection.execute("DELETE FROM operator_sessions WHERE user_id=?", (user_id,))
    connection.execute(
        "UPDATE sessions SET revoked=? WHERE device_id IN (SELECT id FROM devices WHERE user_id=?) AND revoked IS NULL",
        (moment, user_id),
    )
    connection.execute(
        "INSERT INTO enrollments (user_id,code_hash,expires) VALUES (?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET code_hash=excluded.code_hash,expires=excluded.expires",
        (user_id, activation_hash(storage, user_id, code), moment + 72 * 3600),
    )
    return code


def approve_voter_account(storage, connection, user_id: str, actor: str, reason: str) -> str:
    voter = connection.execute("SELECT status FROM users WHERE id=? AND role='voter'", (user_id,)).fetchone()
    if voter is None:
        raise ApiError(404, "voter_not_found", "Không tìm thấy tài khoản cử tri.")
    if voter["status"] != "pending":
        raise ApiError(409, "account_already_approved", "Tài khoản đã được duyệt. Vào Mã kích hoạt nếu cần cấp lại mã.")
    connection.execute("UPDATE users SET status='active' WHERE id=?", (user_id,))
    code = activate_device_with_code(storage, connection, user_id)
    audit(connection, actor, "account.activated", user_id, reason)
    return code
