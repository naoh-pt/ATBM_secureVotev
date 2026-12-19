import secrets
from io import BytesIO

from PIL import Image, ImageOps
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .common import ApiError
from .crypto import decode, encode


PORTRAIT_MAX_BYTES = 120 * 1024
PORTRAIT_MAX_CHARS = (PORTRAIT_MAX_BYTES * 4 + 2) // 3
PORTRAIT_MAX_INPUT_EDGE = 1024
PORTRAIT_EDGE = 720


def portrait_required():
    return ApiError(422, "portrait_required", "Vui lòng cung cấp ảnh chân dung.")


def portrait_missing():
    return ApiError(404, "portrait_not_found", "Chưa có ảnh chân dung.")


def invalid_portrait():
    return ApiError(422, "invalid_portrait", "Ảnh chân dung cần ở định dạng JPEG, tối đa 120 KiB và 1024 × 1024 pixel.")


def normalize_portrait(value: str | None) -> bytes:
    if value is None:
        raise portrait_required()
    try:
        return normalize_jpeg(value)
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise invalid_portrait() from error


def normalize_identity_photo(value: str) -> bytes:
    try:
        return normalize_jpeg(value)
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ApiError(422, "invalid_identity_photo",
                       "Ảnh căn cước cần ở định dạng JPEG, tối đa 120 KiB và 1024 × 1024 pixel.") from error


def normalize_jpeg(value: str) -> bytes:
    data = decode(value, maximum=PORTRAIT_MAX_BYTES)
    with Image.open(BytesIO(data), formats=["JPEG"]) as source:
        if source.format != "JPEG" or max(source.size) > PORTRAIT_MAX_INPUT_EDGE:
            raise ValueError("Oversize image dimensions")
        oriented = ImageOps.exif_transpose(source).convert("RGB")
        oriented.thumbnail((PORTRAIT_EDGE, PORTRAIT_EDGE), Image.Resampling.LANCZOS)
        # Re-encode only the pixels to discard EXIF, ICC profiles and comments.
        pixels = Image.frombytes("RGB", oriented.size, oriented.tobytes())
        for edge, quality in ((PORTRAIT_EDGE, 85), (PORTRAIT_EDGE, 65), (512, 60), (512, 45)):
            pixels.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            output = BytesIO()
            pixels.save(output, format="JPEG", quality=quality, optimize=True)
            if output.tell() <= PORTRAIT_MAX_BYTES:
                return output.getvalue()
    raise ValueError("Image exceeds the size limit")


def voter_portrait_aad(user_id: str) -> bytes:
    return f"secure-vote-voter-portrait-v1:{user_id}".encode()


def protected_portraits(storage) -> AESGCM:
    try:
        return AESGCM(storage.voter_portrait_key())
    except (OSError, RuntimeError) as error:
        raise ApiError(503, "portrait_unavailable", "Dịch vụ ảnh chân dung đang tạm thời gián đoạn.") from error


def store_voter_portrait(storage, connection, user_id: str, jpeg: bytes):
    nonce = secrets.token_bytes(12)
    protected = protected_portraits(storage).encrypt(nonce, jpeg, voter_portrait_aad(user_id))
    connection.execute(
        "INSERT INTO voter_portraits VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET envelope=excluded.envelope",
        (user_id, nonce + protected),
    )


def read_voter_portrait(storage, connection, user_id: str) -> bytes:
    record = connection.execute("SELECT envelope FROM voter_portraits WHERE user_id=?", (user_id,)).fetchone()
    if record is None:
        raise portrait_missing()
    envelope = record["envelope"]
    try:
        return protected_portraits(storage).decrypt(envelope[:12], envelope[12:], voter_portrait_aad(user_id))
    except (InvalidTag, ValueError) as error:
        raise ApiError(503, "portrait_unavailable", "Chưa thể đọc ảnh chân dung. Hãy liên hệ ban tổ chức.") from error


def voter_portrait_response(storage, connection, user_id: str):
    return portrait_response(read_voter_portrait(storage, connection, user_id))


def portrait_response(jpeg: bytes):
    return {"portrait": encode(jpeg)}
