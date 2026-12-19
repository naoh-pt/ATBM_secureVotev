import json
import re
import secrets
import sqlite3
from collections import Counter
from hashlib import sha256

from Crypto.PublicKey import RSA
from fastapi import APIRouter, Request

from . import models
from .auth import authenticated, session_user
from .ballot_rules import (
    BALLOT_VERSION_HEADER, NEW_BALLOT_MODES, OPINION_MODES, ballot_contests, count_ballot,
    read_ballot_style, store_ballot_style, summarize_contest, summarize_ranking, validate_ballot_style,
)
from .common import ApiError, audit, compact_json, identifier, iso, now, parse_time
from .crypto import decode, encode, generate_rsa, unpack_ballot, verify_device
from .enrollment import ALPHABET
from .identity_emails import eligibility_subject
from .media import normalize_portrait, portrait_missing, portrait_response, read_voter_portrait
from .profiles import CANDIDATE_CONTACTS, private_values, store_candidate_contacts, validate_candidate_contact


router = APIRouter(prefix="/api/elections")
KEY_BYTES = 384
SINGLE_CIPHERTEXT_BYTES = 208
MULTIPLE_CIPHERTEXT_BYTES = 1552
RECEIPT_GROUP_LENGTH = 5
BALLOT_AUTHORIZATION_SECONDS = 120
PUBLIC_CANDIDATE_FIELDS = ("id", "position_id", "name", "affiliation", "description", "initials", "experience", "platform")


def get_election(connection, election_id: str):
    election = connection.execute("SELECT * FROM elections WHERE id=?", (election_id,)).fetchone()
    if election is None:
        raise ApiError(404, "election_not_found", "Không tìm thấy cuộc bầu chọn.")
    return election


def status_of(election) -> str:
    if election["results"] is not None:
        return "published"
    moment = now()
    if moment < election["opens"]:
        return "upcoming"
    return "open" if moment < election["closes"] else "closed"


def eligibility_of(connection, election_id: str, user) -> str | None:
    if user is None or user["role"] == "admin":
        return None
    record = connection.execute("SELECT status FROM eligibility WHERE election_id=? AND email_key=?", (election_id, user["email_key"])).fetchone()
    if record is None:
        return "pending"
    if record["status"] == "approved" and user["status"] != "active":
        return "pending"
    return record["status"]


def public_detail(connection, election, user=None, *, include_voter_sources=False) -> dict:
    election_id = election["id"]
    submitted = user is not None and connection.execute(
        "SELECT 1 FROM submissions WHERE election_id=? AND user_id=?", (election_id, user["id"])
    ).fetchone() is not None
    eligibility = eligibility_of(connection, election_id, user)
    reason = None
    if eligibility is not None:
        record = connection.execute("SELECT reason FROM eligibility WHERE election_id=? AND email_key=?", (election_id, user["email_key"])).fetchone()
        if record is not None:
            reason = record["reason"]
    photo_ids = {row["candidate_id"] for row in connection.execute(
        "SELECT candidate_id FROM candidate_portraits WHERE election_id=?", (election_id,)
    )}
    candidates = []
    for candidate in json.loads(election["candidates"]):
        details = {field: candidate.get(field) for field in PUBLIC_CANDIDATE_FIELDS}
        details["has_portrait"] = candidate["id"] in photo_ids
        if include_voter_sources and "voter_id" in candidate:
            details["voter_id"] = candidate["voter_id"]
        candidates.append(details)
    return {
        "id": election_id,
        "title": election["title"],
        "description": election["description"],
        "opens_at": iso(election["opens"]),
        "closes_at": iso(election["closes"]),
        "status": status_of(election),
        "eligibility": eligibility,
        "eligibility_reason": reason,
        "vote_submitted": submitted,
        "candidates": candidates,
        "ballot": read_ballot_style(connection, election_id).model_dump(),
        "encryption_key": encode(election["encryption_public"]),
        "results": json.loads(election["results"]) if election["results"] is not None else None,
    }


def list_details(connection, user=None, *, include_voter_sources=False):
    rows = connection.execute("SELECT * FROM elections ORDER BY opens DESC, id").fetchall()
    return {"elections": [public_detail(connection, row, user, include_voter_sources=include_voter_sources) for row in rows]}


@router.get("")
def list_elections(request: Request):
    user = authenticated(request, optional=True)
    with request.app.state.storage.identity() as connection:
        return list_details(connection, user)


@router.get("/{election_id}")
def election_detail(request: Request, election_id: str):
    user = authenticated(request, optional=True)
    with request.app.state.storage.identity() as connection:
        return public_detail(connection, get_election(connection, election_id), user)


@router.get("/{election_id}/candidates/{candidate_id}/portrait")
def candidate_portrait(request: Request, election_id: str, candidate_id: str):
    with request.app.state.storage.identity() as connection:
        record = connection.execute(
            "SELECT jpeg FROM candidate_portraits WHERE election_id=? AND candidate_id=?", (election_id, candidate_id)
        ).fetchone()
    if record is None:
        raise portrait_missing()
    return portrait_response(record["jpeg"])


def ensure_anonymous(request: Request):
    if "authorization" in request.headers or "cookie" in request.headers:
        raise ApiError(400, "anonymous_request_required", "Hãy tra biên nhận qua kênh không cần đăng nhập.")


def receipt_response(election, receipt: str) -> dict:
    return {"receipt": receipt, "status": "accepted", "election_id": election["id"],
            "election_title": election["title"]}


def new_receipt(connection) -> str:
    while True:
        digits = "".join(secrets.choice(ALPHABET) for _ in range(2 * RECEIPT_GROUP_LENGTH))
        receipt = digits[:RECEIPT_GROUP_LENGTH] + "-" + digits[RECEIPT_GROUP_LENGTH:]
        if connection.execute("SELECT 1 FROM ballot_box.ballots WHERE receipt=?", (receipt,)).fetchone() is None:
            return receipt


def check_ballot_access(connection, request, election_id):
    user = session_user(connection, request)
    if user["role"] != "voter":
        raise ApiError(403, "voter_required", "Chức năng này dành cho cử tri.")
    election = get_election(connection, election_id)
    if connection.execute("SELECT 1 FROM submissions WHERE election_id=? AND user_id=?",
                          (election_id, user["id"])).fetchone():
        return user, None
    if status_of(election) != "open":
        raise ApiError(409, "election_not_open", "Cuộc bầu chọn hiện không mở nhận phiếu.")
    if eligibility_of(connection, election_id, user) != "approved":
        raise ApiError(403, "eligibility_required", "Tư cách cử tri cần được xác nhận. Bạn có thể gửi yêu cầu hỗ trợ.")
    return user, election


@router.post("/{election_id}/ballot-authorization")
def begin_ballot_authorization(request: Request, election_id: str):
    with request.app.state.storage.identity(write=True) as connection:
        user, election = check_ballot_access(connection, request, election_id)
        if election is None:
            return {"status": "already_submitted", "election_id": election_id}
        moment = now()
        challenge_id, nonce = identifier(), secrets.token_bytes(32)
        expires = min(moment + BALLOT_AUTHORIZATION_SECONDS, election["closes"])
        connection.execute("DELETE FROM ballot_authorizations WHERE expires<=?", (moment,))
        connection.execute(
            "INSERT INTO ballot_authorizations (session_id,election_id,id,nonce,expires) VALUES (?,?,?,?,?) "
            "ON CONFLICT(session_id) DO UPDATE SET election_id=excluded.election_id,id=excluded.id,"
            "nonce=excluded.nonce,expires=excluded.expires",
            (user["session_id"], election_id, challenge_id, nonce, expires),
        )
        return {"challenge_id": challenge_id, "nonce": encode(nonce), "expires_at": iso(expires)}


def verify_ballot_authorization(connection, user, election_id, proof, wrapped, iv, ciphertext):
    if proof is None:
        raise ApiError(409, "ballot_auth_required", "Phiếu cần xác thực sinh trắc học. Hãy dùng bản ứng dụng mới nhất.")
    challenge = connection.execute(
        "SELECT a.nonce,a.expires,d.public_key FROM ballot_authorizations a "
        "JOIN devices d ON d.id=? WHERE a.session_id=? AND a.election_id=? AND a.id=?",
        (user["device_id"], user["session_id"], election_id, proof.challenge_id),
    ).fetchone()
    failure = ApiError(409, "invalid_ballot_authorization",
                       "Yêu cầu xác thực đã hết hạn hoặc không khớp lá phiếu. Hãy xác thực lại.")
    if challenge is None or challenge["expires"] <= now():
        raise failure
    digest = sha256(wrapped + iv + ciphertext).digest()
    message = b"secure-vote-cast-v1\0" + election_id.encode() + b"\0" + proof.challenge_id.encode() + b"\0"
    try:
        verify_device(challenge["public_key"], message + challenge["nonce"] + digest,
                      decode(proof.signature, maximum=80))
    except ValueError as error:
        raise failure from error
    connection.execute("DELETE FROM ballot_authorizations WHERE session_id=?", (user["session_id"],))


@router.post("/{election_id}/ballots")
def cast(request: Request, election_id: str, body: models.Ballot):
    storage = request.app.state.storage
    # Validate the active session under the same lock as acceptance and device reissue.
    with storage.voting() as connection:
        user, election = check_ballot_access(connection, request, election_id)
        if election is None:
            return {"status": "already_submitted", "election_id": election_id}
        mode = read_ballot_style(connection, election_id).mode
        if mode in NEW_BALLOT_MODES and request.headers.get(BALLOT_VERSION_HEADER) != "4":
            raise ApiError(409, "ballot_update_required", "Hãy cập nhật ứng dụng để mở và gửi kiểu lá phiếu này.")
        multiple = mode != "single"
        try:
            wrapped = decode(body.wrapped_key, size=KEY_BYTES, maximum=KEY_BYTES)
            iv = decode(body.iv, size=12)
            ciphertext = decode(body.ciphertext, maximum=MULTIPLE_CIPHERTEXT_BYTES)
        except ValueError as error:
            raise ApiError(422, "invalid_envelope", "Dữ liệu lá phiếu đã mã hóa không hợp lệ.") from error
        if multiple and len(ciphertext) == SINGLE_CIPHERTEXT_BYTES:
            raise ApiError(409, "ballot_update_required", "Cập nhật ứng dụng để bỏ phiếu cho đợt bầu nhiều lựa chọn.")
        expected_size = MULTIPLE_CIPHERTEXT_BYTES if multiple else SINGLE_CIPHERTEXT_BYTES
        if len(ciphertext) != expected_size:
            raise ApiError(422, "invalid_envelope", "Dữ liệu lá phiếu đã mã hóa không đúng kiểu đợt bầu.")
        verify_ballot_authorization(connection, user, election_id, body.authorization, wrapped, iv, ciphertext)
        receipt = new_receipt(connection)
        connection.execute("INSERT INTO submissions (election_id,user_id) VALUES (?,?)",
                           (election_id, user["id"]))
        connection.execute(
            "INSERT INTO ballot_box.ballots (election_id,receipt,wrapped_key,iv,ciphertext) VALUES (?,?,?,?,?)",
            (election_id, receipt, wrapped, iv, ciphertext),
        )
        # Return the acceptance time to the submitting device without persisting it in the ballot box.
        return {**receipt_response(election, receipt), "received_at": iso(now())}


@router.get("/{election_id}/ballots/{receipt}")
def verify_receipt(request: Request, election_id: str, receipt: str):
    ensure_anonymous(request)
    compact = re.sub(r"[\s-]", "", receipt)
    if (len(compact) == 2 * RECEIPT_GROUP_LENGTH and compact.isascii()
            and all(character in ALPHABET for character in compact.upper())):
        compact = compact.upper()
        receipt = compact[:RECEIPT_GROUP_LENGTH] + "-" + compact[RECEIPT_GROUP_LENGTH:]
    storage = request.app.state.storage
    with storage.ballots() as connection:
        row = connection.execute("SELECT 1 FROM ballots WHERE election_id=? AND receipt=?", (election_id, receipt)).fetchone()
    if row is None:
        raise ApiError(404, "ballot_not_found", "Không tìm thấy biên nhận trong cuộc bầu chọn này.")
    with storage.identity() as connection:
        return receipt_response(get_election(connection, election_id), receipt)


def election_values(storage, connection, payload: models.Election, existing_candidates=None):
    try:
        opens, closes = parse_time(payload.opens_at), parse_time(payload.closes_at)
    except (ValueError, OverflowError, OSError) as error:
        raise ApiError(422, "invalid_schedule", "Thời gian cần có múi giờ theo định dạng ISO 8601.") from error
    if closes <= max(opens, now()):
        raise ApiError(422, "invalid_schedule", "Thời điểm kết thúc phải sau thời điểm bắt đầu và sau thời điểm hiện tại.")
    style = payload.ballot or models.BallotStyle()
    opinion = style.mode in OPINION_MODES
    if not 2 <= len(payload.candidates) <= 20:
        label = "phương án" if opinion else "ứng viên"
        raise ApiError(422, "invalid_candidates", f"Cần từ 2 đến 20 {label}.")
    validate_ballot_style(style, payload.candidates)
    candidates = []
    portraits = {}
    contacts = {}
    candidate_ids = set()
    voter_ids = set()
    existing_candidates = existing_candidates or {}
    for candidate in payload.candidates:
        choice = candidate.model_dump(include=set(PUBLIC_CANDIDATE_FIELDS))
        choice["id"] = candidate.id or identifier()
        if choice["id"] in candidate_ids:
            raise ApiError(422, "invalid_candidates", "Mỗi lựa chọn cần có mã riêng.")
        candidate_ids.add(choice["id"])
        if opinion:
            candidates.append(choice)
            continue
        previous = existing_candidates.get(choice["id"], {})
        previous_voter = previous.get("voter_id")
        voter_id = candidate.voter_id or previous_voter
        if voter_id:
            if voter_id in voter_ids or (previous_voter and previous_voter != voter_id):
                raise ApiError(422, "invalid_candidate_voter", "Mỗi cử tri chỉ được chọn một lần. Hãy bỏ ứng viên cũ nếu cần thay người.")
            voter_ids.add(voter_id)
            if voter_id != previous_voter or candidate.use_voter_portrait:
                active = connection.execute(
                    "SELECT 1 FROM users WHERE id=? AND role='voter' AND status='active'", (voter_id,),
                ).fetchone()
                if not active:
                    raise ApiError(422, "invalid_candidate_voter", "Hãy chọn một cử tri có tài khoản đang hoạt động.")
            choice["voter_id"] = voter_id
        if candidate.use_voter_portrait:
            if not voter_id or candidate.portrait is not None:
                raise ApiError(422, "invalid_candidate_portrait", "Hãy chọn một nguồn ảnh công khai cho ứng viên.")
            try:
                portraits[choice["id"]] = read_voter_portrait(storage, connection, voter_id)
            except ApiError as error:
                if error.code != "portrait_not_found":
                    raise
                raise ApiError(422, "portrait_required", "Cử tri này chưa có ảnh hồ sơ. Hãy chọn ảnh ứng viên.") from error
        elif candidate.portrait is not None or choice["id"] not in existing_candidates or voter_id != previous_voter:
            portraits[choice["id"]] = normalize_portrait(candidate.portrait)
        for field in ("experience", "platform"):
            if field in candidate.model_fields_set:
                choice[field] = choice[field] or None
            else:
                choice[field] = previous.get(field)
        contact = private_values(candidate, CANDIDATE_CONTACTS)
        if contact:
            contacts[choice["id"]] = validate_candidate_contact(contact)
        choice["initials"] = candidate.initials or "".join(word[0].upper() for word in candidate.name.split()[-2:])
        candidates.append(choice)
    values = payload.title, payload.description, opens, closes, compact_json(candidates)
    return values, portraits, candidate_ids, contacts


def store_candidate_portraits(connection, election_id: str, portraits: dict[str, bytes]):
    connection.executemany(
        "INSERT INTO candidate_portraits VALUES (?,?,?) ON CONFLICT(election_id,candidate_id) DO UPDATE SET jpeg=excluded.jpeg",
        [(election_id, candidate_id, jpeg) for candidate_id, jpeg in portraits.items()],
    )


def approve_initial_voters(connection, election_id: str, voter_ids, actor: str):
    reason = "Được chọn khi tạo đợt bầu."
    for voter_id in dict.fromkeys(voter_ids):
        voter = connection.execute(
            "SELECT email_key FROM users WHERE id=? AND role='voter' AND status='active'", (voter_id,),
        ).fetchone()
        if voter is None:
            raise ApiError(422, "invalid_eligible_voter", "Một tài khoản đã chọn không còn là cử tri đang hoạt động. Hãy kiểm tra lại danh sách.")
        email_key = voter["email_key"]
        connection.execute("INSERT INTO eligibility (election_id,email_key,status,reason) VALUES (?,?,'approved',?)",
                           (election_id, email_key, reason))
        audit(connection, actor, "eligibility.approved", eligibility_subject(election_id, email_key), reason)


def create_election(storage, payload: models.Election, actor: str, *, eligible_voter_ids=()):
    election_id = payload.id or identifier()
    with storage.identity() as connection:
        duplicate = connection.execute("SELECT 1 FROM elections WHERE id=?", (election_id,)).fetchone()
        if duplicate:
            raise ApiError(409, "election_exists", "Mã cuộc bầu chọn đã được sử dụng.")
        values, portraits, _, contacts = election_values(storage, connection, payload)
    private_encryption, public_encryption = generate_rsa()
    created = []
    try:
        with storage.identity(write=True) as connection:
            connection.execute(
                "INSERT INTO elections (id,title,description,opens,closes,candidates,encryption_public) VALUES (?,?,?,?,?,?,?)",
                (election_id, *values, public_encryption),
            )
            store_ballot_style(connection, election_id, payload.ballot)
            audit(connection, actor, "election.created", election_id)
            approve_initial_voters(connection, election_id, eligible_voter_ids, actor)
            created.append(storage.write_key(election_id, "tally", private_encryption))
            store_candidate_portraits(connection, election_id, portraits)
            store_candidate_contacts(storage, connection, election_id, contacts)
            return public_detail(connection, get_election(connection, election_id), include_voter_sources=True)
    except (sqlite3.IntegrityError, FileExistsError) as error:
        for path in created:
            path.unlink(missing_ok=True)
        raise ApiError(409, "election_exists", "Mã cuộc bầu chọn đã được sử dụng.") from error
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def close_demo_election(storage, election_id: str, actor: str):
    with storage.voting() as connection:
        election = get_election(connection, election_id)
        moment = now()
        if moment <= election["opens"]:
            raise ApiError(409, "election_not_open", "Đợt bầu cần mở trước khi kết thúc sớm.")
        if election["results"] is None and moment < election["closes"]:
            connection.execute("UPDATE elections SET closes=? WHERE id=?", (moment, election_id))
            audit(connection, actor, "election.closed_early", election_id, "Kết thúc sớm trong buổi demo.")
        return public_detail(connection, get_election(connection, election_id))


def publish_results(storage, election_id: str, actor: str):
    with storage.voting() as connection:
        election = get_election(connection, election_id)
        if election["results"] is not None:
            return public_detail(connection, election)
        if now() < election["closes"]:
            raise ApiError(409, "election_not_closed", "Kết quả chỉ được công bố sau thời điểm kết thúc.")
        tally_key = RSA.import_key(storage.read_key(election_id, "tally"))
        style = read_ballot_style(connection, election_id)
        choices = json.loads(election["candidates"])
        contests = ballot_contests(style, choices)
        contest_by_candidate = {candidate_id: contest for contest in contests for candidate_id in contest.candidates}
        counts = dict.fromkeys((candidate["id"] for candidate in choices), 0)
        participated = dict.fromkeys((contest.id for contest in contests), 0)
        rankings = Counter()
        total = invalid = blank = 0
        rows = connection.execute(
            "SELECT wrapped_key,iv,ciphertext FROM ballot_box.ballots WHERE election_id=?", (election_id,))
        for row in rows:
            total += 1
            try:
                selections = unpack_ballot(tally_key, election_id, row, multiple=style.mode != "single")
                touched = count_ballot(selections, contest_by_candidate)
            except (ValueError, KeyError):
                invalid += 1
                continue
            if not touched:
                blank += 1
            if style.mode == "ranked" and selections:
                rankings[tuple(selections)] += 1
            for candidate_id in (selections[:1] if style.mode == "ranked" else selections):
                counts[candidate_id] += 1
            for contest_id in touched:
                participated[contest_id] += 1

        valid = total - invalid
        results = {
            "total_ballots": total,
            "valid_ballots": valid,
            "invalid_ballots": invalid,
            "blank_ballots": blank,
            "published_at": iso(now()),
            "candidates": [{"candidate_id": candidate_id, "votes": votes} for candidate_id, votes in counts.items()],
        }
        if style.mode == "ranked":
            results["ranked"] = summarize_ranking(contests[0].candidates, rankings)
        elif style.mode in OPINION_MODES:
            results["response_ballots"] = valid - blank
        elif style.mode != "single":
            results["contests"] = [summarize_contest(contest, counts, valid - participated[contest.id])
                                   for contest in contests]
        connection.execute("UPDATE elections SET results=? WHERE id=?", (compact_json(results), election_id))
        audit(connection, actor, "election.published", election_id)
        return public_detail(connection, get_election(connection, election_id))
