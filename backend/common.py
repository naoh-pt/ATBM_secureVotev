import json
import re
import secrets
import time
from datetime import datetime, timezone

from .crypto import encode


PORTRAIT_PRESENCE = "EXISTS(SELECT 1 FROM voter_portraits p WHERE p.user_id=u.id) AS has_portrait"


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


def now() -> int:
    return int(time.time())


def iso(value: int) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> int:
    value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError("Timezone is required")
    return int(value.timestamp())


def identifier() -> str:
    return secrets.token_hex(12)


def secret_token() -> str:
    return encode(secrets.token_bytes(32))


def email_address(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\.[a-z]{2,63}", value):
        raise ApiError(422, "invalid_email", "Địa chỉ email không hợp lệ.")
    return value


def audit(connection, actor: str, action: str, subject: str, reason: str | None = None):
    connection.execute(
        "INSERT INTO audit (actor,action,subject,reason,created) VALUES (?,?,?,?,?)",
        (actor, action, subject, reason, now()),
    )


def compact_json(value) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
