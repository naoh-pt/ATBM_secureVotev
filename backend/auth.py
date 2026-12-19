import hmac
import secrets

from fastapi import APIRouter, Request

from . import models
from .common import ApiError, PORTRAIT_PRESENCE, audit, email_address, identifier, iso, now, secret_token
from .crypto import check_password, decode, device_key, encode, hash_password, token_hash, verify_device
from .enrollment import matches_activation_code
from .identity_documents import DUPLICATE_IDENTITY_EVENT, citizen_id_tag, store_identity_document
from .identity_emails import email_actor, lookup_email_key, remember_email
from .media import normalize_identity_photo, normalize_portrait, store_voter_portrait, voter_portrait_response
from .profiles import PROFILE_ENVELOPE, USER_SELECT, VOTER_DETAILS, private_values, store_voter_profile, user_info, voter_profile_response


router = APIRouter(prefix="/api/auth")
ACCESS_LIFETIME = 10 * 60
REFRESH_LIFETIME = 7 * 24 * 3600
CHALLENGE_LIFETIME = 120

SESSION_QUERY = f"""
SELECT u.*, {PORTRAIT_PRESENCE}, {PROFILE_ENVELOPE}, d.id AS device_id, d.revoked AS device_revoked, s.id AS session_id,
       s.revoked AS session_revoked, s.access_expires, s.refresh_expires
FROM sessions s JOIN devices d ON d.id=s.device_id JOIN users u ON u.id=d.user_id
"""


def authenticated(request: Request, *, optional: bool = False, admin: bool = False):
    with request.app.state.storage.identity() as connection:
        return session_user(connection, request, optional=optional, admin=admin)


def session_user(connection, request: Request, *, optional: bool = False, admin: bool = False):
    header = request.headers.get("authorization", "")
    if not header and optional:
        return None
    scheme, _, access = header.partition(" ")
    if scheme.lower() != "bearer" or not 1 <= len(access) <= 128:
        raise invalid_session()
    user = connection.execute(SESSION_QUERY + " WHERE s.access_hash=?", (token_hash(access),)).fetchone()
    if (user is None or user["status"] != "active" or user["device_revoked"] is not None or user["session_revoked"] is not None
            or min(user["access_expires"], user["refresh_expires"]) <= now()):
        raise invalid_session()
    if admin and (user["role"] != "admin" or user["status"] != "active"):
        raise ApiError(403, "admin_required", "Chức năng này yêu cầu quyền quản trị.")
    return user


def password_user(request: Request, body: models.PasswordProof):
    email = email_address(body.email)
    storage = request.app.state.storage
    email_key = lookup_email_key(storage, email)
    with storage.identity() as connection:
        user = connection.execute("SELECT * FROM users WHERE email_key=?", (email_key,)).fetchone()
    if not check_password(body.password, user["password_hash"] if user else None):
        raise ApiError(401, "invalid_credentials", "Email hoặc mật khẩu chưa đúng.")
    return user


def validate_new_password(password: str):
    if len(password) < 12 or len(password.encode()) > 256:
        raise ApiError(422, "invalid_password", "Mật khẩu cần từ 12 đến 128 ký tự và tối đa 256 byte UTF-8.")


def invalid_session():
    return ApiError(401, "invalid_session", "Phiên đã hết hạn hoặc bị thu hồi. Vui lòng đăng nhập lại.")


def issue_tokens(storage, connection, user, device_id: str, session_id: str | None = None) -> dict:
    access, refresh = secret_token(), secret_token()
    moment = now()
    values = (token_hash(access), token_hash(refresh), moment + ACCESS_LIFETIME)
    if session_id is None:
        connection.execute(
            "INSERT INTO sessions (access_hash,refresh_hash,access_expires,refresh_expires,id,device_id) VALUES (?,?,?,?,?,?)",
            (*values, moment + REFRESH_LIFETIME, identifier(), device_id),
        )
    else:
        connection.execute("UPDATE sessions SET access_hash=?,refresh_hash=?,access_expires=? WHERE id=?", (*values, session_id))
    return {"access_token": access, "refresh_token": refresh, "expires_in": ACCESS_LIFETIME,
            "user": user_info(storage, connection, user)}


def device_grant_hash(user, grant: str) -> str:
    return token_hash(f"device-login-v1\0{user['password_hash']}\0{grant}")


def new_challenge(connection, user_id: str, public_key: bytes, name: str, enrollment_hash: str | None = None):
    challenge_id, nonce = identifier(), secrets.token_bytes(32)
    moment = now()
    connection.execute("DELETE FROM challenges WHERE expires<=?", (moment,))
    connection.execute("DELETE FROM challenges WHERE user_id=? AND public_key=?", (user_id, public_key))
    expires = moment + CHALLENGE_LIFETIME
    connection.execute("INSERT INTO challenges VALUES (?,?,?,?,?,?,?)",
                       (challenge_id, user_id, public_key, name, nonce, enrollment_hash, expires))
    return {"challenge_id": challenge_id, "nonce": encode(nonce), "expires_at": iso(expires)}


@router.post("/register", status_code=201)
def register(request: Request, body: models.Registration):
    email = email_address(body.email)
    validate_new_password(body.password)
    identity_photo = normalize_identity_photo(body.identity_photo)
    jpeg = normalize_portrait(body.portrait) if body.portrait is not None else None
    profile = {**private_values(body, VOTER_DETAILS), "full_name": body.full_name}
    user_id = identifier()
    encoded_password = hash_password(body.password)
    storage = request.app.state.storage
    number_tag = citizen_id_tag(storage, body.citizen_id)
    email_key = lookup_email_key(storage, email)
    with storage.identity(write=True) as connection:
        existing_document = connection.execute(
            "SELECT user_id FROM voter_identity_documents WHERE number_tag=?", (number_tag,)
        ).fetchone()
        if existing_document is not None:
            audit(connection, "system", DUPLICATE_IDENTITY_EVENT, existing_document["user_id"])
        elif connection.execute("SELECT 1 FROM users WHERE email_key=?", (email_key,)).fetchone() is None:
            remember_email(storage, connection, email)
            connection.execute(
                "INSERT INTO users VALUES (?,?,?,?,?,?)",
                (user_id, email_key, "", encoded_password, "voter", "pending"),
            )
            store_voter_profile(storage, connection, user_id, profile)
            store_identity_document(storage, connection, user_id, number_tag, body.citizen_id, identity_photo)
            if jpeg is not None:
                store_voter_portrait(storage, connection, user_id, jpeg)
            audit(connection, email_actor(email_key), "account.registered", user_id)
            return {"status": "pending"}
    raise ApiError(409, "account_exists",
                   "Chưa thể tạo tài khoản với thông tin này. Hãy đăng nhập nếu đã đăng ký hoặc liên hệ ban bầu cử.")


@router.post("/challenge")
def challenge(request: Request, body: models.Challenge):
    user = password_user(request, body)
    storage = request.app.state.storage
    if not body.device_public_key:
        raise ApiError(422, "device_key_required", "Ứng dụng cần cung cấp khóa gắn với thiết bị.")
    try:
        public_key = device_key(body.device_public_key)
    except ValueError as error:
        raise ApiError(422, "invalid_device_key", "Khóa thiết bị chưa hợp lệ.") from error
    with storage.identity(write=True) as connection:
        moment = now()
        current = connection.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        if (current["email_key"] != user["email_key"]
                or not hmac.compare_digest(current["password_hash"], user["password_hash"])):
            raise ApiError(401, "invalid_credentials", "Email hoặc mật khẩu chưa đúng.")
        device = connection.execute(
            "SELECT id,revoked FROM devices WHERE user_id=? AND public_key=?", (user["id"], public_key)
        ).fetchone()
        enrollment_hash = None
        if device is None or device["revoked"] is not None:
            enrollment = connection.execute("SELECT * FROM enrollments WHERE user_id=?", (user["id"],)).fetchone()
            if current["status"] != "active":
                raise ApiError(403, "account_pending", "Tài khoản đang chờ ban bầu cử duyệt và cấp mã kích hoạt.")
            if (not enrollment or enrollment["expires"] <= moment or not body.enrollment_code or
                    not matches_activation_code(storage, user["id"], body.enrollment_code, enrollment["code_hash"])):
                raise ApiError(403, "enrollment_required",
                               "Cần mã kích hoạt mới còn hiệu lực. Chọn Hỗ trợ kích hoạt thiết bị nếu cần cấp lại.")
            enrollment_hash = enrollment["code_hash"]
        return new_challenge(connection, user["id"], public_key, body.device_name or "Thiết bị Android", enrollment_hash)


@router.post("/returning-device")
def returning_device(request: Request, body: models.ReturningDevice):
    storage = request.app.state.storage
    email_key = lookup_email_key(storage, email_address(body.email))
    checked = password_user(request, body) if body.password is not None else None
    failure = ApiError(403, "device_login_required", "Hãy xác minh lại thiết bị bằng mật khẩu và sinh trắc học.")
    with storage.identity(write=True) as connection:
        user = connection.execute(USER_SELECT + " WHERE u.email_key=?", (email_key,)).fetchone()
        if user is None:
            raise failure
        if checked is not None and not hmac.compare_digest(user["password_hash"], checked["password_hash"]):
            raise ApiError(401, "invalid_credentials", "Email hoặc mật khẩu chưa đúng.")
        device = connection.execute(
            "SELECT d.* FROM devices d JOIN device_login_grants g ON g.device_id=d.id "
            "WHERE d.user_id=? AND d.revoked IS NULL AND g.grant_hash=?",
            (user["id"], device_grant_hash(user, body.device_grant)),
        ).fetchone()
        if device is None:
            raise failure
        return new_challenge(connection, user["id"], device["public_key"], device["name"])


@router.post("/verify")
def verify(request: Request, body: models.ChallengeProof):
    failure = ApiError(401, "invalid_challenge", "Yêu cầu xác thực đã hết hạn hoặc chữ ký thiết bị chưa hợp lệ.")
    storage = request.app.state.storage
    with storage.identity(write=True) as connection:
        item = connection.execute("SELECT * FROM challenges WHERE id=?", (body.challenge_id,)).fetchone()
        if item is None:
            raise failure
        connection.execute("DELETE FROM challenges WHERE id=?", (body.challenge_id,))
        response = None
        if item["expires"] > now():
            try:
                verify_device(item["public_key"], item["nonce"], decode(body.signature, maximum=80))
            except ValueError:
                pass
            else:
                response = sign_in(storage, connection, item)
    if response is None:
        raise failure
    return response


def sign_in(storage, connection, item):
    user = connection.execute(USER_SELECT + " WHERE u.id=?", (item["user_id"],)).fetchone()
    if user["status"] != "active":
        return None
    device = connection.execute(
        "SELECT * FROM devices WHERE user_id=? AND public_key=?", (user["id"], item["public_key"])
    ).fetchone()
    if device is not None and device["revoked"] is None:
        device_id = device["id"]
    else:
        current = now()
        if item["enrollment_hash"] is None:
            return None
        used = connection.execute(
            "DELETE FROM enrollments WHERE user_id=? AND code_hash=? AND expires>?",
            (user["id"], item["enrollment_hash"], current),
        ).rowcount
        if not used:
            return None
        connection.execute("DELETE FROM challenges WHERE user_id=?", (user["id"],))
        device_id = device["id"] if device else identifier()
        connection.execute(
            "INSERT INTO devices (id,user_id,public_key,name,created) VALUES (?,?,?,?,?) "
            "ON CONFLICT(user_id,public_key) DO UPDATE SET name=excluded.name,created=excluded.created,revoked=NULL",
            (device_id, user["id"], item["public_key"], item["device_name"], current),
        )
        audit(connection, email_actor(user["email_key"]), "device.enrolled", device_id)
    grant = secret_token()
    connection.execute(
        "INSERT INTO device_login_grants (device_id,grant_hash) VALUES (?,?) "
        "ON CONFLICT(device_id) DO UPDATE SET grant_hash=excluded.grant_hash",
        (device_id, device_grant_hash(user, grant)),
    )
    return {**complete_device_session(storage, connection, user, device_id), "device_grant": grant}


def complete_device_session(storage, connection, user, device_id: str):
    audit(connection, email_actor(user["email_key"]), "auth.signed_in", device_id)
    connection.execute("UPDATE sessions SET revoked=? WHERE device_id=? AND revoked IS NULL", (now(), device_id))
    return issue_tokens(storage, connection, user, device_id)


@router.post("/refresh")
def refresh(request: Request, body: models.Refresh):
    refresh_hash = token_hash(body.refresh_token)
    storage = request.app.state.storage
    with storage.identity(write=True) as connection:
        moment = now()
        connection.execute("DELETE FROM spent_refresh_tokens WHERE expires<=?", (moment,))
        replay = connection.execute("SELECT session_id FROM spent_refresh_tokens WHERE token_hash=?", (refresh_hash,)).fetchone()
        if replay:
            connection.execute("UPDATE sessions SET revoked=? WHERE id=? AND revoked IS NULL", (moment, replay["session_id"]))
            audit(connection, "system", "auth.refresh_reuse", replay["session_id"])
        else:
            user = connection.execute(SESSION_QUERY + " WHERE s.refresh_hash=?", (refresh_hash,)).fetchone()
            if user and user["device_revoked"] is None and user["session_revoked"] is None and user["refresh_expires"] > moment:
                connection.execute(
                    "INSERT INTO spent_refresh_tokens VALUES (?,?,?)", (refresh_hash, user["session_id"], user["refresh_expires"])
                )
                return issue_tokens(storage, connection, user, user["device_id"], user["session_id"])
    raise invalid_session()


@router.post("/logout")
def logout(request: Request, body: models.Refresh):
    value = token_hash(body.refresh_token)
    with request.app.state.storage.identity(write=True) as connection:
        user = connection.execute(SESSION_QUERY + " WHERE s.refresh_hash=?", (value,)).fetchone()
        if user and user["session_revoked"] is None:
            connection.execute("UPDATE sessions SET revoked=? WHERE id=?", (now(), user["session_id"]))
            connection.execute("DELETE FROM ballot_authorizations WHERE session_id=?", (user["session_id"],))
            audit(connection, email_actor(user["email_key"]), "auth.signed_out", user["session_id"])
    return {"status": "revoked"}


@router.get("/me")
def me(request: Request):
    user = authenticated(request)
    storage = request.app.state.storage
    with storage.identity() as connection:
        return user_info(storage, connection, user)


@router.get("/profile")
def own_profile(request: Request):
    user = authenticated(request)
    storage = request.app.state.storage
    with storage.identity() as connection:
        return voter_profile_response(storage, connection, user)


@router.patch("/profile")
@router.put("/profile")
def update_profile(request: Request, body: models.Profile):
    user = authenticated(request)
    values = private_values(body, VOTER_DETAILS)
    if body.full_name is not None:
        values["full_name"] = body.full_name
    if not values and body.portrait is None:
        raise ApiError(422, "profile_change_required", "Cập nhật thông tin hồ sơ hoặc chọn ảnh chân dung mới.")
    jpeg = normalize_portrait(body.portrait) if body.portrait is not None else None
    storage = request.app.state.storage
    with storage.identity(write=True) as connection:
        if values:
            store_voter_profile(storage, connection, user["id"], values)
        if jpeg is not None:
            store_voter_portrait(storage, connection, user["id"], jpeg)
        audit(connection, email_actor(user["email_key"]), "account.profile_updated", user["id"])
        return user_info(storage, connection, connection.execute(USER_SELECT + " WHERE u.id=?", (user["id"],)).fetchone())


@router.get("/profile/portrait")
def own_portrait(request: Request):
    user = authenticated(request)
    storage = request.app.state.storage
    with storage.identity() as connection:
        return voter_portrait_response(storage, connection, user["id"])


@router.post("/password")
def update_password(request: Request, body: models.PasswordUpdate):
    user = authenticated(request)
    if not check_password(body.current_password, user["password_hash"]):
        raise ApiError(401, "invalid_credentials", "Mật khẩu hiện tại chưa đúng.")
    validate_new_password(body.new_password)
    if hmac.compare_digest(body.current_password.encode(), body.new_password.encode()):
        raise ApiError(422, "password_unchanged", "Hãy chọn mật khẩu mới khác mật khẩu hiện tại.")
    next_hash = hash_password(body.new_password)
    with request.app.state.storage.identity(write=True) as connection:
        updated = connection.execute(
            "UPDATE users SET password_hash=? WHERE id=? AND password_hash=?",
            (next_hash, user["id"], user["password_hash"]),
        ).rowcount
        if not updated:
            raise invalid_session()
        moment = now()
        connection.execute("DELETE FROM challenges WHERE user_id=?", (user["id"],))
        connection.execute(
            "UPDATE sessions SET revoked=? WHERE device_id IN (SELECT id FROM devices WHERE user_id=?) AND revoked IS NULL",
            (moment, user["id"]),
        )
        audit(connection, email_actor(user["email_key"]), "account.password_changed", user["id"])
    return {"status": "revoked"}


@router.get("/devices")
def devices(request: Request):
    user = authenticated(request)
    with request.app.state.storage.identity() as connection:
        records = connection.execute("SELECT * FROM devices WHERE user_id=? ORDER BY created DESC", (user["id"],)).fetchall()
    return {"devices": [
        {"id": row["id"], "name": row["name"], "status": "active" if row["revoked"] is None else "revoked",
         "created_at": iso(row["created"]), "current": row["id"] == user["device_id"]} for row in records
    ]}


@router.delete("/devices/{device_id}")
def revoke_device(request: Request, device_id: str):
    user = authenticated(request)
    with request.app.state.storage.identity(write=True) as connection:
        device = connection.execute("SELECT * FROM devices WHERE id=? AND user_id=?", (device_id, user["id"])).fetchone()
        if device is None:
            raise ApiError(404, "device_not_found", "Không tìm thấy thiết bị.")
        if device["revoked"] is None:
            moment = now()
            connection.execute("UPDATE devices SET revoked=? WHERE id=?", (moment, device_id))
            connection.execute("UPDATE sessions SET revoked=? WHERE device_id=? AND revoked IS NULL", (moment, device_id))
            connection.execute("DELETE FROM challenges WHERE user_id=? AND public_key=?", (user["id"], device["public_key"]))
            audit(connection, email_actor(user["email_key"]), "device.revoked", device_id)
    return {"status": "revoked"}
