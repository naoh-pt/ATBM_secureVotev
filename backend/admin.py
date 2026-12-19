import hmac
import json

from fastapi import APIRouter, Request

from . import models
from .account_setup import activation_details
from .auth import authenticated, password_user
from .ballot_rules import BALLOT_VERSION_HEADER, NEW_BALLOT_MODES, OPINION_MODES, read_ballot_style, store_ballot_style
from .common import ApiError, PORTRAIT_PRESENCE, audit, email_address, identifier, iso, now
from .enrollment import activate_device_with_code
from .elections import create_election, election_values, get_election, list_details, public_detail, publish_results, store_candidate_portraits
from .identity_documents import DUPLICATE_IDENTITY_EVENT, read_citizen_id, read_identity_photo
from .identity_emails import email_actor, eligibility_subject, read_email, remember_email, render_audit_email
from .media import portrait_response, read_voter_portrait
from .profiles import (
    PROFILE_ENVELOPE, USER_SELECT, candidate_contact, store_candidate_contacts, user_info, voter_name,
    voter_profile_response,
)


router = APIRouter(prefix="/api/admin")
support = APIRouter(prefix="/api/support")


@router.get("/elections")
def admin_elections(request: Request):
    authenticated(request, admin=True)
    with request.app.state.storage.identity() as connection:
        return list_details(connection, include_voter_sources=True)


@router.post("/elections", status_code=201)
def admin_create_election(request: Request, body: models.ElectionCreation):
    admin = authenticated(request, admin=True)
    return create_election(request.app.state.storage, body, email_actor(admin["email_key"]),
                           eligible_voter_ids=body.eligible_voter_ids)


@router.put("/elections/{election_id}")
def admin_edit_election(request: Request, election_id: str, body: models.Election):
    admin = authenticated(request, admin=True)
    return edit_election(request.app.state.storage, election_id, body, email_actor(admin["email_key"]),
                         allow_new_modes=request.headers.get(BALLOT_VERSION_HEADER) == "4")


def edit_election(storage, election_id: str, body: models.Election, actor: str, *, allow_new_modes=True):
    if body.id is not None and body.id != election_id:
        raise ApiError(422, "invalid_election_id", "Mã cuộc bầu chọn không thể thay đổi.")
    with storage.identity(write=True) as connection:
        election = get_election(connection, election_id)
        if now() >= election["opens"]:
            raise ApiError(409, "election_locked", "Cuộc bầu chọn đã bắt đầu. Danh sách ứng viên và lịch đã được khóa.")
        existing_mode = read_ballot_style(connection, election_id).mode
        if ((body.ballot is None and existing_mode != "single")
                or (existing_mode in NEW_BALLOT_MODES and not allow_new_modes)):
            raise ApiError(409, "ballot_update_required", "Cần trình cấu hình hỗ trợ kiểu đợt bầu này.")
        existing = {candidate["id"]: candidate for candidate in json.loads(election["candidates"])}
        values, portraits, ids, contacts = election_values(storage, connection, body, existing)
        connection.execute("UPDATE elections SET title=?,description=?,opens=?,closes=?,candidates=? WHERE id=?", (*values, election_id))
        store_ballot_style(connection, election_id, body.ballot)
        opinion = body.ballot is not None and body.ballot.mode in OPINION_MODES
        removed_ids = existing.keys() if opinion else existing.keys() - ids
        removed = [(election_id, candidate_id) for candidate_id in removed_ids]
        for table in ("candidate_portraits", "candidate_contacts"):
            connection.executemany(f"DELETE FROM {table} WHERE election_id=? AND candidate_id=?", removed)
        store_candidate_portraits(connection, election_id, portraits)
        store_candidate_contacts(storage, connection, election_id, contacts)
        audit(connection, actor, "election.edited", election_id)
        return public_detail(connection, get_election(connection, election_id), include_voter_sources=True)


@router.get("/elections/{election_id}/candidates/{candidate_id}/profile")
def admin_candidate_profile(request: Request, election_id: str, candidate_id: str):
    admin = authenticated(request, admin=True)
    storage = request.app.state.storage
    with storage.identity(write=True) as connection:
        election = get_election(connection, election_id)
        if not any(candidate["id"] == candidate_id for candidate in json.loads(election["candidates"])):
            raise ApiError(404, "candidate_not_found", "Không tìm thấy ứng viên trong đợt bầu.")
        response = candidate_contact(storage, connection, election_id, candidate_id)
        audit(connection, email_actor(admin["email_key"]), "candidate.contact_viewed", f"{election_id}:{candidate_id}")
        return response


@router.get("/voters")
def admin_voters(request: Request):
    authenticated(request, admin=True)
    return registered_voters(request.app.state.storage)


def registered_voters(storage, *, status=None):
    with storage.identity() as connection:
        query = USER_SELECT + " WHERE u.role='voter'"
        parameters = ()
        if status is not None:
            query += " AND u.status=?"
            parameters = (status,)
        rows = connection.execute(query, parameters).fetchall()
        voters = [user_info(storage, connection, row) for row in rows]
    return {"voters": sorted(voters, key=lambda voter: (voter["full_name"].casefold(), voter["email"]))}


@router.get("/candidate-sources")
def admin_candidate_sources(request: Request):
    authenticated(request, admin=True)
    return candidate_sources(request.app.state.storage)


def candidate_sources(storage):
    with storage.identity() as connection:
        rows = connection.execute(USER_SELECT + " WHERE u.role='voter' AND u.status='active'").fetchall()
        voters = []
        for row in rows:
            profile = voter_profile_response(storage, connection, row)
            voters.append({field: profile[field] for field in ("id", "full_name", "email", "affiliation", "has_portrait")})
    return {"voters": sorted(voters, key=lambda voter: (voter["full_name"].casefold(), voter["email"]))}


@router.get("/voters/{user_id}/profile")
def admin_voter_profile(request: Request, user_id: str):
    admin = authenticated(request, admin=True)
    return voter_profile(request.app.state.storage, user_id, email_actor(admin["email_key"]))


def voter_profile(storage, user_id: str, actor: str):
    with storage.identity(write=True) as connection:
        user = connection.execute(USER_SELECT + " WHERE u.id=? AND u.role='voter'", (user_id,)).fetchone()
        if user is None:
            raise ApiError(404, "voter_not_found", "Không tìm thấy tài khoản cử tri.")
        response = voter_profile_response(storage, connection, user)
        response["citizen_id"] = read_citizen_id(storage, connection, user_id)
        audit(connection, actor, "voter.profile_viewed", user_id)
        return response


@router.get("/voters/{user_id}/portrait")
def admin_voter_portrait(request: Request, user_id: str):
    admin = authenticated(request, admin=True)
    return portrait_response(voter_portrait(request.app.state.storage, user_id, email_actor(admin["email_key"])))


def voter_portrait(storage, user_id: str, actor: str):
    with storage.identity(write=True) as connection:
        if connection.execute("SELECT 1 FROM users WHERE id=? AND role='voter'", (user_id,)).fetchone() is None:
            raise ApiError(404, "voter_not_found", "Không tìm thấy tài khoản cử tri.")
        jpeg = read_voter_portrait(storage, connection, user_id)
        audit(connection, actor, "voter.portrait_viewed", user_id)
        return jpeg


@router.get("/voters/{user_id}/identity-photo")
def admin_identity_photo(request: Request, user_id: models.Identifier):
    admin = authenticated(request, admin=True)
    jpeg = voter_identity_photo(request.app.state.storage, user_id, email_actor(admin["email_key"]))
    return portrait_response(jpeg)


def voter_identity_photo(storage, user_id: str, actor: str):
    with storage.identity(write=True) as connection:
        jpeg = read_identity_photo(storage, connection, user_id)
        audit(connection, actor, "voter.identity_photo_viewed", user_id)
        return jpeg


def registration_identity_conflicts(storage):
    with storage.identity() as connection:
        rows = connection.execute(
            """SELECT u.email_key, COUNT(*) AS attempts, MAX(a.created) AS last_seen
               FROM audit a JOIN users u ON u.id=a.subject
               WHERE a.action=? GROUP BY u.id ORDER BY last_seen DESC,u.id LIMIT 20""",
            (DUPLICATE_IDENTITY_EVENT,),
        ).fetchall()
        return [{"account_email": read_email(storage, connection, row["email_key"]),
                 "attempts": row["attempts"], "last_seen": iso(row["last_seen"])} for row in rows]


@router.get("/elections/{election_id}/eligibility")
def admin_eligibility(request: Request, election_id: str):
    authenticated(request, admin=True)
    return list_eligibility(request.app.state.storage, election_id)


def list_eligibility(storage, election_id: str):
    with storage.identity() as connection:
        get_election(connection, election_id)
        rows = connection.execute(
            f"""SELECT u.id,u.email_key,u.full_name,u.status,COALESCE(e.status,'pending') AS eligibility,e.reason,
                       {PORTRAIT_PRESENCE},{PROFILE_ENVELOPE},
                       EXISTS(SELECT 1 FROM submissions s WHERE s.election_id=? AND s.user_id=u.id) AS vote_submitted
               FROM users u LEFT JOIN eligibility e ON e.email_key=u.email_key AND e.election_id=? WHERE u.role='voter'
               UNION ALL
               SELECT NULL,e.email_key,NULL,'unregistered',e.status,e.reason,0,NULL,0
               FROM eligibility e WHERE e.election_id=? AND NOT EXISTS(SELECT 1 FROM users u WHERE u.email_key=e.email_key)""",
            (election_id, election_id, election_id),
        ).fetchall()
        voters = [
            {**{field: row[field] for field in ("id", "status", "eligibility", "reason")},
             "email": read_email(storage, connection, row["email_key"]),
             "full_name": voter_name(storage, row, row["id"]), "has_portrait": bool(row["has_portrait"]),
             "vote_submitted": bool(row["vote_submitted"])}
            for row in rows
        ]
    return {"voters": sorted(voters, key=lambda voter: voter["email"])}


@router.put("/elections/{election_id}/eligibility")
def admin_set_eligibility(request: Request, election_id: str, body: models.Eligibility):
    admin = authenticated(request, admin=True)
    return set_eligibility(request.app.state.storage, election_id, body, email_actor(admin["email_key"]))


def set_eligibility(storage, election_id: str, body: models.Eligibility, actor: str):
    email = email_address(body.email)
    with storage.identity(write=True) as connection:
        election = get_election(connection, election_id)
        if now() >= election["closes"]:
            raise ApiError(409, "election_locked", "Danh sách cử tri đã được khóa khi thời hạn bỏ phiếu kết thúc.")
        email_key = remember_email(storage, connection, email)
        user = connection.execute("SELECT * FROM users WHERE email_key=?", (email_key,)).fetchone()
        if user is not None and user["role"] != "voter":
            raise ApiError(422, "voter_required", "Tài khoản quản trị không thuộc danh sách cử tri.")
        if user and body.eligibility != "approved" and connection.execute(
            "SELECT 1 FROM submissions WHERE election_id=? AND user_id=?", (election_id, user["id"])
        ).fetchone():
            raise ApiError(409, "eligibility_locked", "Hòm phiếu đã nhận phiếu của tài khoản này. Quyền bầu đã sử dụng được giữ trong danh sách.")
        connection.execute(
            "INSERT INTO eligibility (election_id,email_key,status,reason) VALUES (?,?,?,?) "
            "ON CONFLICT(election_id,email_key) DO UPDATE SET status=excluded.status,reason=excluded.reason",
            (election_id, email_key, body.eligibility, body.reason),
        )
        response = {"email": email, "eligibility": body.eligibility, "reason": body.reason}
        audit(connection, actor, f"eligibility.{body.eligibility}",
              eligibility_subject(election_id, email_key), body.reason)
    return response


@router.post("/elections/{election_id}/publish")
def admin_publish(request: Request, election_id: str):
    admin = authenticated(request, admin=True)
    return publish_results(request.app.state.storage, election_id, email_actor(admin["email_key"]))


@router.post("/voters/{user_id}/recover")
def admin_recover_voter(request: Request, user_id: str, body: models.DeviceRecovery):
    admin = authenticated(request, admin=True)
    storage = request.app.state.storage
    with storage.identity(write=True) as connection:
        user = connection.execute("SELECT role,status,email_key FROM users WHERE id=?", (user_id,)).fetchone()
        if user is None or user["role"] != "voter":
            raise ApiError(404, "voter_not_found", "Không tìm thấy tài khoản cử tri.")
        if user["status"] != "active":
            raise ApiError(409, "account_pending", "Tài khoản cần được xác minh trước khi khôi phục thiết bị.")
        code = activate_device_with_code(storage, connection, user_id)
        audit(connection, email_actor(admin["email_key"]), "device.recovery_authorized", user_id, body.reason)
        return activation_details(connection, user_id, read_email(storage, connection, user["email_key"]), code)


def view_support(row) -> dict:
    return {**{field: row[field] for field in ("id", "election_id", "category", "message", "status", "resolution")},
            "created_at": iso(row["created"])}


@support.post("", status_code=201)
def submit_support(request: Request, body: models.SupportRequest):
    user = password_user(request, body)
    item_id = identifier()
    with request.app.state.storage.identity(write=True) as connection:
        current = connection.execute("SELECT password_hash,status FROM users WHERE id=?", (user["id"],)).fetchone()
        if not hmac.compare_digest(user["password_hash"], current["password_hash"]):
            raise ApiError(401, "invalid_credentials", "Email hoặc mật khẩu chưa đúng.")
        if body.category == "device":
            if current["status"] != "active":
                raise ApiError(409, "account_pending", "Tài khoản đang chờ duyệt. Ban bầu cử sẽ cấp mã sau khi xác minh đăng ký.")
            pending = connection.execute(
                "SELECT id,status FROM support WHERE user_id=? AND category='device' AND status IN ('open','in_review')",
                (user["id"],),
            ).fetchone()
            if pending:
                return {"id": pending["id"], "status": pending["status"], "already_open": True}
        if body.election_id is not None:
            get_election(connection, body.election_id)
        connection.execute(
            "INSERT INTO support (id,user_id,election_id,category,message,status,created) VALUES (?,?,?,?,?,?,?)",
            (item_id, user["id"], body.election_id, body.category, body.message, "open", now()),
        )
        audit(connection, email_actor(user["email_key"]), "support.opened", item_id)
    return {"id": item_id, "status": "open"}


@support.post("/status")
def own_support(request: Request, body: models.PasswordProof):
    user = password_user(request, body)
    with request.app.state.storage.identity() as connection:
        rows = connection.execute(
            "SELECT id,election_id,category,message,status,resolution,created FROM support WHERE user_id=? ORDER BY created DESC,id",
            (user["id"],),
        ).fetchall()
    return {"requests": [view_support(row) for row in rows]}


@router.get("/support")
def admin_support(request: Request):
    authenticated(request, admin=True)
    return list_support(request.app.state.storage)


def list_support(storage):
    with storage.identity() as connection:
        rows = connection.execute(
            f"""SELECT s.id,s.election_id,s.category,s.message,s.status,s.resolution,s.created,
                      u.email_key,u.full_name,u.id AS profile_user_id,u.status AS account_status,{PROFILE_ENVELOPE}
               FROM support s JOIN users u ON u.id=s.user_id ORDER BY s.status='resolved', s.created, s.id"""
        ).fetchall()
        requests = [{**view_support(row), "email": read_email(storage, connection, row["email_key"]),
                     "full_name": voter_name(storage, row, row["profile_user_id"]),
                     "account_status": row["account_status"]} for row in rows]
    return {"requests": requests}


@router.put("/support/{item_id}")
def admin_resolve_support(request: Request, item_id: str, body: models.SupportUpdate):
    admin = authenticated(request, admin=True)
    return resolve_support(request.app.state.storage, item_id, body, email_actor(admin["email_key"]))


def pending_support(connection, item_id: str):
    row = connection.execute(
        """SELECT s.category,s.status,s.user_id,u.status AS account_status,u.email_key
           FROM support s JOIN users u ON u.id=s.user_id WHERE s.id=?""", (item_id,)
    ).fetchone()
    if row is None:
        raise ApiError(404, "support_not_found", "Không tìm thấy yêu cầu hỗ trợ.")
    if row["status"] == "resolved":
        raise ApiError(409, "support_resolved", "Yêu cầu đã được xử lý. Hãy cập nhật danh sách.")
    return row


def save_support_response(connection, item_id: str, status: str, resolution: str, actor: str):
    connection.execute("UPDATE support SET status=?,resolution=? WHERE id=?", (status, resolution, item_id))
    audit(connection, actor, f"support.{status}", item_id)
    return {"id": item_id, "status": status, "resolution": resolution}


def resolve_support(storage, item_id: str, body: models.SupportUpdate, actor: str):
    with storage.identity(write=True) as connection:
        pending_support(connection, item_id)
        return save_support_response(connection, item_id, body.status, body.resolution, actor)


@router.post("/support/{item_id}/reissue")
def admin_reissue_support(request: Request, item_id: models.Identifier, body: models.DeviceRecovery):
    admin = authenticated(request, admin=True)
    return reissue_support(request.app.state.storage, item_id, body, email_actor(admin["email_key"]))


def reissue_support(storage, item_id: str, body: models.DeviceRecovery, actor: str):
    with storage.identity(write=True) as connection:
        row = pending_support(connection, item_id)
        if row["category"] != "device" or row["account_status"] != "active":
            raise ApiError(409, "device_request_required", "Chỉ cấp mã cho yêu cầu thiết bị của tài khoản đã duyệt.")
        user_id = row["user_id"]
        code = activate_device_with_code(storage, connection, user_id)
        audit(connection, actor, "device.recovery_authorized", user_id, body.reason)
        result = save_support_response(connection, item_id, "resolved",
                                       "Đã cấp mã kích hoạt mới. Nhận mã qua kênh liên hệ đã xác minh với ban bầu cử.", actor)
        return {**result, **activation_details(connection, user_id, read_email(storage, connection, row["email_key"]), code)}


@router.get("/audit")
def admin_audit(request: Request):
    authenticated(request, admin=True)
    storage = request.app.state.storage
    with storage.identity() as connection:
        events = connection.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 250").fetchall()
        elections = {row["id"]: row for row in connection.execute("SELECT id,title,candidates FROM elections")}
        email_cache = {}

        def resolve_email(email_key):
            if email_key not in email_cache:
                email_cache[email_key] = read_email(storage, connection, email_key)
            return email_cache[email_key]

        result = []
        for event in events:
            subject = render_audit_email(event["subject"], resolve_email)
            action = event["action"]
            item = {"id": event["id"], "actor": render_audit_email(event["actor"], resolve_email),
                    "action": action, "subject": subject, "reason": event["reason"], "created_at": iso(event["created"])}
            if action.startswith(("election.", "eligibility.", "candidate.", "demo.", "accounts.")):
                election_id, _, object_id = subject.partition(":")
                election = elections.get(election_id)
                if election is not None:
                    if object_id and action.startswith("candidate."):
                        object_id = next((candidate["name"] for candidate in json.loads(election["candidates"])
                                          if candidate["id"] == object_id), object_id)
                    item["subject_label"] = f"{election['title']} · {object_id}" if object_id else election["title"]
            result.append(item)
    return {"events": result}
