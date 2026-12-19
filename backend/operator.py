import hmac
import ipaddress
from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse

from . import models
from .account_setup import activate_new_account, activation_details
from .admin import (
    candidate_sources, edit_election, list_eligibility, list_support, registered_voters,
    registration_identity_conflicts, reissue_support, resolve_support, set_eligibility,
    voter_identity_photo, voter_portrait, voter_profile,
)
from .auth import password_user, validate_new_password
from .common import ApiError, audit, email_address, now, secret_token
from .crypto import hash_password, token_hash
from .elections import close_demo_election, create_election, list_details, publish_results
from .enrollment import activate_device_with_code, approve_voter_account
from .identity_emails import email_actor, lookup_email_key, read_email


router = APIRouter(prefix="/operator")
WEB = Path(__file__).with_name("operator_web")
SESSION_COOKIE = "vote_v2_operator_session"
SESSION_LIFETIME = 8 * 3600
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
       "form-action 'none'; base-uri 'none'; frame-ancestors 'none'")


class AdminRegistration(models.PasswordProof):
    full_name: models.Short


def loopback(value: str | None) -> bool:
    if value == "localhost":
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def local_request(request: Request):
    if request.client is None or not loopback(request.client.host) or not loopback(request.url.hostname):
        raise ApiError(404, "operator_unavailable", "Trang quản trị demo chỉ mở trên máy chạy backend.")
    if request.method not in {"GET", "HEAD"}:
        if request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}":
            raise ApiError(403, "operator_origin", "Thực hiện thao tác từ trang quản trị trên trình duyệt.")


def operator_admin(request: Request):
    local_request(request)
    token = request.cookies.get(SESSION_COOKIE, "")
    failure = ApiError(401, "operator_required", "Đăng nhập bằng tài khoản quản trị để tiếp tục.")
    if len(token) != 43 or not token.isascii():
        raise failure
    with request.app.state.storage.identity() as connection:
        user = connection.execute(
            "SELECT u.*, s.password_version FROM operator_sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=? AND s.expires>? AND u.role='admin' AND u.status='active'",
            (token_hash(token), now()),
        ).fetchone()
    if user is None or not hmac.compare_digest(user["password_version"], token_hash(user["password_hash"])):
        raise failure
    return user


@router.get("", dependencies=[Depends(local_request)])
def operator_page():
    return FileResponse(WEB / "index.html", headers={"Content-Security-Policy": CSP})


@router.get("/app.js", dependencies=[Depends(local_request)])
def operator_script():
    return FileResponse(WEB / "app.js", media_type="text/javascript")


@router.get("/style.css", dependencies=[Depends(local_request)])
def operator_styles():
    return FileResponse(WEB / "style.css", media_type="text/css")


@router.post("/api/login", dependencies=[Depends(local_request)])
def login(request: Request, body: models.PasswordProof, response: Response):
    user = password_user(request, body)
    if user["role"] != "admin" or user["status"] != "active":
        raise ApiError(403, "admin_required", "Chức năng này yêu cầu tài khoản quản trị đang hoạt động.")
    token = secret_token()
    moment = now()
    with request.app.state.storage.identity(write=True) as connection:
        current = connection.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        if not hmac.compare_digest(current["password_hash"], user["password_hash"]):
            raise ApiError(401, "invalid_credentials", "Email hoặc mật khẩu chưa đúng.")
        connection.execute("DELETE FROM operator_sessions WHERE expires<=?", (moment,))
        old_token = request.cookies.get(SESSION_COOKIE, "")
        if len(old_token) == 43:
            connection.execute("DELETE FROM operator_sessions WHERE token_hash=?", (token_hash(old_token),))
        connection.execute("INSERT INTO operator_sessions VALUES (?,?,?,?)",
                           (token_hash(token), user["id"], token_hash(user["password_hash"]), moment + SESSION_LIFETIME))
        audit(connection, email_actor(user["email_key"]), "operator.signed_in", user["id"])
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_LIFETIME, path="/operator",
                        secure=request.url.scheme == "https", httponly=True, samesite="strict")
    return {"email": email_address(body.email)}


@router.post("/api/logout", dependencies=[Depends(local_request)])
def logout(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE, "")
    if len(token) == 43:
        with request.app.state.storage.identity(write=True) as connection:
            connection.execute("DELETE FROM operator_sessions WHERE token_hash=?", (token_hash(token),))
    response.delete_cookie(SESSION_COOKIE, path="/operator", samesite="strict", httponly=True,
                           secure=request.url.scheme == "https")
    return {"status": "signed_out"}


@router.get("/api/session")
def session(request: Request, user=Depends(operator_admin)):
    storage = request.app.state.storage
    with storage.identity() as connection:
        return {"email": read_email(storage, connection, user["email_key"])}


@router.get("/api/dashboard", dependencies=[Depends(operator_admin)])
def dashboard(request: Request):
    storage = request.app.state.storage
    with storage.identity() as connection:
        elections = list_details(connection, include_voter_sources=True)["elections"]
        eligible = {row["election_id"]: row["total"] for row in connection.execute(
            "SELECT e.election_id, COUNT(*) AS total FROM eligibility e JOIN users u ON u.email_key=e.email_key "
            "WHERE e.status='approved' AND u.role='voter' AND u.status='active' GROUP BY e.election_id"
        )}
        active = connection.execute("SELECT COUNT(*) FROM users WHERE role='voter' AND status='active'").fetchone()[0]
    with storage.ballots() as connection:
        counts = {row["election_id"]: row["total"] for row in connection.execute(
            "SELECT election_id, COUNT(*) AS total FROM ballots GROUP BY election_id"
        )}
    for election in elections:
        election_id = election["id"]
        election["received"] = counts.get(election_id, 0)
        election["eligible"] = eligible.get(election_id, 0)
    return {"elections": elections, "active_voters": active}


@router.get("/api/accounts", dependencies=[Depends(operator_admin)])
def accounts(request: Request):
    storage = request.app.state.storage
    with storage.identity() as connection:
        rows = connection.execute("SELECT email_key,role,status FROM users").fetchall()
        results = [{"email": read_email(storage, connection, row["email_key"]),
                    "role": row["role"], "status": row["status"]} for row in rows]
    return {"accounts": sorted(results, key=lambda item: item["email"])}


@router.get("/api/candidate-sources", dependencies=[Depends(operator_admin)])
def web_candidate_sources(request: Request):
    return candidate_sources(request.app.state.storage)


@router.get("/api/voters", dependencies=[Depends(operator_admin)])
def web_voters(request: Request):
    return registered_voters(request.app.state.storage, status="active")


@router.get("/api/registrations", dependencies=[Depends(operator_admin)])
def registrations(request: Request):
    storage = request.app.state.storage
    return {**registered_voters(storage, status="pending"), "identity_conflicts": registration_identity_conflicts(storage)}


@router.get("/api/registrations/{user_id}/profile")
def registration_profile(request: Request, user_id: models.Identifier, admin=Depends(operator_admin)):
    return voter_profile(request.app.state.storage, user_id, email_actor(admin["email_key"]))


@router.get("/api/registrations/{user_id}/portrait")
def registration_portrait(request: Request, user_id: models.Identifier, admin=Depends(operator_admin)):
    jpeg = voter_portrait(request.app.state.storage, user_id, email_actor(admin["email_key"]))
    return Response(content=jpeg, media_type="image/jpeg")


@router.get("/api/registrations/{user_id}/identity-photo")
def registration_identity_photo(request: Request, user_id: models.Identifier, admin=Depends(operator_admin)):
    jpeg = voter_identity_photo(request.app.state.storage, user_id, email_actor(admin["email_key"]))
    return Response(content=jpeg, media_type="image/jpeg")


@router.post("/api/registrations/{user_id}/approve")
def approve_registration(request: Request, user_id: models.Identifier, body: models.Recovery, admin=Depends(operator_admin)):
    storage = request.app.state.storage
    with storage.identity(write=True) as connection:
        code = approve_voter_account(storage, connection, user_id, email_actor(admin["email_key"]), body.reason)
        email_key, = connection.execute("SELECT email_key FROM users WHERE id=?", (user_id,)).fetchone()
        return activation_details(connection, user_id, read_email(storage, connection, email_key), code)


@router.post("/api/admins", status_code=201)
def create_admin(request: Request, body: AdminRegistration, admin=Depends(operator_admin)):
    storage = request.app.state.storage
    email = email_address(body.email)
    validate_new_password(body.password)
    email_key = lookup_email_key(storage, email)
    password_hash = hash_password(body.password)
    with storage.identity(write=True) as connection:
        if connection.execute("SELECT 1 FROM users WHERE email_key=?", (email_key,)).fetchone():
            raise ApiError(409, "account_exists", "Email này đã có tài khoản.")
        user_id, code = activate_new_account(storage, connection, email, "admin", password_hash,
                                             {"full_name": body.full_name}, None, email_actor(admin["email_key"]))
        return activation_details(connection, user_id, email, code)


@router.post("/api/accounts/reissue")
def reissue_account(request: Request, body: models.OperatorReissue, admin=Depends(operator_admin)):
    storage = request.app.state.storage
    email = email_address(body.email)
    email_key = lookup_email_key(storage, email)
    with storage.identity(write=True) as connection:
        row = connection.execute("SELECT id,status FROM users WHERE email_key=?", (email_key,)).fetchone()
        if row is None or row["status"] != "active":
            raise ApiError(404, "active_account_not_found", "Chọn tài khoản đã được xác minh.")
        user_id = row["id"]
        code = activate_device_with_code(storage, connection, user_id)
        audit(connection, email_actor(admin["email_key"]), "device.recovery_authorized", user_id, body.reason)
        return activation_details(connection, user_id, email, code)


@router.get("/api/elections/{election_id}/eligibility", dependencies=[Depends(operator_admin)])
def web_eligibility(request: Request, election_id: models.Identifier):
    return list_eligibility(request.app.state.storage, election_id)


@router.put("/api/elections/{election_id}/eligibility")
def web_set_eligibility(request: Request, election_id: models.Identifier, body: models.Eligibility, admin=Depends(operator_admin)):
    return set_eligibility(request.app.state.storage, election_id, body, email_actor(admin["email_key"]))


@router.post("/api/elections", status_code=201)
def web_create_election(request: Request, body: models.ElectionCreation, admin=Depends(operator_admin)):
    return create_election(request.app.state.storage, body, email_actor(admin["email_key"]),
                           eligible_voter_ids=body.eligible_voter_ids)


@router.put("/api/elections/{election_id}")
def web_edit_election(request: Request, election_id: models.Identifier, body: models.Election, admin=Depends(operator_admin)):
    return edit_election(request.app.state.storage, election_id, body, email_actor(admin["email_key"]))


@router.post("/api/elections/{election_id}/close")
def close_early(request: Request, election_id: models.Identifier, admin=Depends(operator_admin)):
    return close_demo_election(request.app.state.storage, election_id, email_actor(admin["email_key"]))


@router.post("/api/elections/{election_id}/publish")
def publish(request: Request, election_id: models.Identifier, admin=Depends(operator_admin)):
    return publish_results(request.app.state.storage, election_id, email_actor(admin["email_key"]))


@router.get("/api/support", dependencies=[Depends(operator_admin)])
def web_support(request: Request):
    return list_support(request.app.state.storage)


@router.put("/api/support/{item_id}")
def web_resolve_support(request: Request, item_id: models.Identifier, body: models.SupportUpdate, admin=Depends(operator_admin)):
    return resolve_support(request.app.state.storage, item_id, body, email_actor(admin["email_key"]))


@router.post("/api/support/{item_id}/reissue")
def web_reissue_support(request: Request, item_id: models.Identifier, body: models.DeviceRecovery, admin=Depends(operator_admin)):
    return reissue_support(request.app.state.storage, item_id, body, email_actor(admin["email_key"]))
