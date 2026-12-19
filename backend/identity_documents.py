import hmac
import secrets

from cryptography.exceptions import InvalidTag

from .common import ApiError
from .identity_emails import LOOKUP_KEY_NAME, checked_key
from .profiles import open_profile, profile_cipher, seal


DUPLICATE_IDENTITY_EVENT = "account.registration_identity_conflict"


def citizen_id_tag(storage, citizen_id: str) -> bytes:
    message = f"secure-vote-citizen-id-lookup-v1\0{citizen_id}".encode()
    return hmac.digest(checked_key(storage, LOOKUP_KEY_NAME), message, "sha256")


def document_context(user_id: str, field: str) -> bytes:
    return f"secure-vote-voter-identity-v1:{user_id}:{field}".encode()


def store_identity_document(storage, connection, user_id: str, tag: bytes, citizen_id: str, jpeg: bytes):
    cipher = profile_cipher(storage)
    number = seal(cipher, document_context(user_id, "number"), {"citizen_id": citizen_id})
    nonce = secrets.token_bytes(12)
    photo = nonce + cipher.encrypt(nonce, jpeg, document_context(user_id, "photo"))
    connection.execute(
        "INSERT INTO voter_identity_documents (user_id,number_tag,number_envelope,photo_envelope) VALUES (?,?,?,?)",
        (user_id, tag, number, photo),
    )


def read_citizen_id(storage, connection, user_id: str) -> str | None:
    record = connection.execute(
        "SELECT number_envelope FROM voter_identity_documents WHERE user_id=?", (user_id,)
    ).fetchone()
    if record is None:
        return None
    return open_profile(profile_cipher(storage), document_context(user_id, "number"), record["number_envelope"])["citizen_id"]


def read_identity_photo(storage, connection, user_id: str) -> bytes:
    record = connection.execute(
        "SELECT photo_envelope FROM voter_identity_documents WHERE user_id=?", (user_id,)
    ).fetchone()
    if record is None:
        raise ApiError(404, "identity_photo_not_found", "Hồ sơ chưa có ảnh căn cước.")
    photo = record["photo_envelope"]
    try:
        return profile_cipher(storage).decrypt(photo[:12], photo[12:], document_context(user_id, "photo"))
    except (InvalidTag, ValueError) as error:
        raise ApiError(503, "identity_photo_unavailable", "Chưa thể đọc ảnh căn cước.") from error
