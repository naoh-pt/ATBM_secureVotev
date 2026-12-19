import json
import os
import secrets
from contextlib import contextmanager
from pathlib import Path

from .common import ApiError, audit, identifier, iso, now
from .crypto import encode, hash_password
from .elections import create_election
from .enrollment import activate_device_with_code, matches_activation_code
from .identity_emails import SUBJECT_PREFIX, email_actor, lookup_email_key, remember_email
from .media import normalize_portrait, read_voter_portrait, store_voter_portrait
from .models import Candidate, Election
from .profiles import USER_SELECT, candidate_contact, store_candidate_contacts, store_voter_profile, voter_fields


TITLE = "Bầu đại diện thành viên"
DESCRIPTION = "Thành viên bầu một đại diện để tổng hợp ý kiến, tham gia thảo luận và theo dõi việc thực hiện các đề xuất chung."
ELIGIBILITY_REASON = "Đủ điều kiện tham gia theo danh sách cử tri của đợt bầu."
DOMAIN = "bophieu.com"
ADMIN_EMAIL = f"quantri@{DOMAIN}"
ELECTION_ID = "bau-dai-dien-thanh-vien"
ACTOR = "operator.account-setup"
PREPARED_ACTION = "accounts.login_prepared"
ROTATED_ACTION = "accounts.passwords_rotated"
LEGACY_ELECTION_ID = "demo-bau-dai-dien-trinh-dien"
LEGACY_DOMAIN = "demo.phongphieu.example"
LEGACY_ACTOR = "operator.seed-demo-accounts"
LEGACY_ACTION = "demo.accounts_provisioned"
VOTERS = (
    ("Nguyễn Minh An", "annm", "Điều phối hoạt động"),
    ("Trần Ngọc Bảo", "baotn", "Phát triển cộng đồng"),
    ("Lê Thanh Chi", "chilt", "Học tập và chia sẻ"),
    ("Phạm Tuấn Duy", "duypt", "Điều phối hoạt động"),
    ("Võ Hương Giang", "giangvh", "Phát triển cộng đồng"),
    ("Bùi Quốc Huy", "huybq", "Học tập và chia sẻ"),
    ("Đặng Khánh Ly", "lydk", "Điều phối hoạt động"),
    ("Hồ Gia Minh", "minhhg", "Phát triển cộng đồng"),
    ("Đỗ Hà My", "mydh", "Học tập và chia sẻ"),
    ("Vũ Anh Thư", "thuva", "Điều phối hoạt động"),
)


def portrait_asset(filename: str) -> str:
    path = Path(__file__).resolve().parent / "demo_portraits" / filename
    return encode(path.read_bytes())


def candidates() -> list[Candidate]:
    return [
        Candidate(
            id="phuong-linh", name="Trần Phương Linh", affiliation="Điều phối hoạt động", initials="PL",
            description="Đề xuất buổi lắng nghe định kỳ và cập nhật tiến độ cho từng đề xuất.",
            experience="Điều phối các buổi thảo luận và tổng hợp kiến nghị của thành viên.",
            platform="Tổ chức buổi lắng nghe hàng tháng và công bố tiến độ xử lý kiến nghị.",
            contact_email=f"linhtp@{DOMAIN}", contact_phone="+12025550181", portrait=portrait_asset("candidate-1.jpg"),
        ),
        Candidate(
            id="minh-quan", name="Lê Minh Quân", affiliation="Nhóm học tập", initials="MQ",
            description="Ưu tiên làm rõ tiêu chí phân bổ nguồn lực cho các sáng kiến học tập.",
            experience="Phụ trách tổng hợp nhu cầu học tập và tổ chức các buổi chia sẻ kỹ năng.",
            platform="Công bố tiêu chí phân bổ nguồn lực và mở đăng ký sáng kiến theo quý.",
            contact_email=f"quanlm@{DOMAIN}", contact_phone="+12025550182", portrait=portrait_asset("candidate-2.jpg"),
        ),
        Candidate(
            id="thao-nguyen", name="Vũ Thảo Nguyên", affiliation="Nhóm kết nối", initials="TN",
            description="Đề xuất thêm khung giờ tham gia và một kênh góp ý riêng tư.",
            experience="Tổ chức các buổi gặp mặt và tiếp nhận ý kiến từ thành viên mới.",
            platform="Luân phiên giờ họp và báo cáo định kỳ các chủ đề do thành viên phản ánh.",
            contact_email=f"nguyenvt@{DOMAIN}", contact_phone="+12025550183", portrait=portrait_asset("candidate-3.jpg"),
        ),
    ]


def new_demo_password(used: set[str]) -> str:
    while True:
        password = secrets.token_urlsafe(18)
        if password not in used:
            used.add(password)
            return password


def credentials_path(storage) -> Path:
    return storage.identity_path.parent / "tai-khoan" / "danh-sach-tai-khoan.json"


def encoded_document(document: dict) -> bytes:
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"


@contextmanager
def credential_file(storage, path: Path):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    owned = False

    def write(document):
        nonlocal owned
        storage.write_private_file(path, encoded_document(document))
        owned = True

    try:
        yield write
    except BaseException:
        if owned:
            path.unlink(missing_ok=True)
        raise


def activate_new_account(storage, connection, email: str, role: str, password_hash: str,
                         profile: dict, portrait: bytes | None, actor: str) -> tuple[str, str]:
    user_id = identifier()
    email_key = remember_email(storage, connection, email)
    connection.execute(
        "INSERT INTO users (id,email_key,full_name,password_hash,role,status) VALUES (?,?,?,?,?,?)",
        (user_id, email_key, "", password_hash, role, "active"),
    )
    store_voter_profile(storage, connection, user_id, profile)
    if portrait is not None:
        store_voter_portrait(storage, connection, user_id, portrait)
    activation_code = activate_device_with_code(storage, connection, user_id)
    audit(connection, actor, "account.bootstrapped", user_id)
    return user_id, activation_code


def activation_details(connection, user_id: str, email: str, code: str) -> dict:
    expires, = connection.execute("SELECT expires FROM enrollments WHERE user_id=?", (user_id,)).fetchone()
    return {"email": email, "activation_code": code, "activation_expires_at": iso(expires)}


def new_logins(storage, connection) -> list[dict]:
    used = set()
    accounts = []
    for index, (name, alias, group) in enumerate(VOTERS, 1):
        email = f"vote.{alias}@{DOMAIN}"
        profile = {
            "full_name": name, "affiliation": group, "phone": f"+120255501{index:02d}",
            "birth_date": f"{1997 + index % 7}-{index:02d}-{index + 6:02d}",
        }
        password = new_demo_password(used)
        portrait = normalize_portrait(portrait_asset(f"voter-{alias}.jpg"))
        user_id, code = activate_new_account(storage, connection, email, "voter", hash_password(password),
                                             profile, portrait, ACTOR)
        connection.execute(
            "INSERT INTO eligibility (election_id,email_key,status,reason) VALUES (?,?,?,?)",
            (ELECTION_ID, lookup_email_key(storage, email), "approved", ELIGIBILITY_REASON),
        )
        accounts.append({"role": "voter", "full_name": name, "password": password,
                         **activation_details(connection, user_id, email, code)})
    password = new_demo_password(used)
    name = "Ban bầu cử"
    user_id, code = activate_new_account(storage, connection, ADMIN_EMAIL, "admin", hash_password(password),
                                         {"full_name": name}, None, ACTOR)
    accounts.append({"role": "admin", "full_name": name, "password": password,
                     **activation_details(connection, user_id, ADMIN_EMAIL, code)})
    return accounts


def rotate_login(storage, connection, old_email: str, email: str, role: str, used: set[str],
                 profile_changes: tuple[str, str, str]) -> dict:
    old_key = lookup_email_key(storage, old_email)
    user = connection.execute(USER_SELECT + " WHERE u.email_key=?", (old_key,)).fetchone()
    if user is None or user["role"] != role or not connection.execute(
        "SELECT 1 FROM audit WHERE actor=? AND action='account.bootstrapped' AND subject=?",
        (LEGACY_ACTOR, user["id"]),
    ).fetchone():
        raise ValueError("Danh sách tài khoản hiện tại thiếu một hồ sơ cần chuyển đổi.")
    user_id = user["id"]
    email_key = lookup_email_key(storage, email)
    if connection.execute("SELECT 1 FROM users WHERE email_key=? UNION ALL SELECT 1 FROM eligibility WHERE email_key=? LIMIT 1",
                          (email_key, email_key)).fetchone():
        raise ValueError(f"Địa chỉ {email} đã có trong danh sách tài khoản hoặc cử tri.")
    remember_email(storage, connection, email)
    password = new_demo_password(used)
    connection.execute("UPDATE users SET email_key=?,password_hash=? WHERE id=?",
                       (email_key, hash_password(password), user_id))
    connection.execute("UPDATE eligibility SET email_key=? WHERE email_key=?", (email_key, old_key))
    connection.execute("UPDATE eligibility SET reason=? WHERE election_id=? AND email_key=? AND reason=?",
                       (ELIGIBILITY_REASON, LEGACY_ELECTION_ID, email_key,
                        "Tài khoản minh họa của đợt bầu thử nghiệm."))
    field, old_value, new_value = profile_changes
    profile = voter_fields(storage, user, user_id)
    if profile.get(field) == old_value:
        store_voter_profile(storage, connection, user_id, {field: new_value})
        profile[field] = new_value
    code = activate_device_with_code(storage, connection, user_id)
    audit(connection, ACTOR, "account.login_updated", user_id)
    connection.execute("UPDATE audit SET actor=? WHERE actor=? AND action='account.bootstrapped' AND subject=?",
                       (ACTOR, LEGACY_ACTOR, user_id))
    connection.execute("UPDATE audit SET actor=? WHERE actor=?", (email_actor(email_key), email_actor(old_key)))
    connection.execute(
        """UPDATE audit SET subject=substr(subject,1,length(subject)-?) || ?
           WHERE action LIKE 'eligibility.%' AND substr(subject,1,?)=? AND substr(subject,-?)=?""",
        (len(old_key), email_key, len(SUBJECT_PREFIX), SUBJECT_PREFIX, len(old_key) + 1, f":{old_key}"),
    )
    return {"role": role, "full_name": profile.get("full_name") or "Tài khoản", "password": password,
            **activation_details(connection, user_id, email, code)}


def prepare_legacy_logins(storage, connection) -> list[dict]:
    used = set()
    accounts = [
        rotate_login(
            storage, connection, f"trinh-dien.cutri{index:02d}@{LEGACY_DOMAIN}", f"vote.{alias}@{DOMAIN}",
            "voter", used, ("affiliation", f"Nhóm minh họa {(index - 1) % 3 + 1}", group),
        )
        for index, (_, alias, group) in enumerate(VOTERS, 1)
    ]
    accounts.append(rotate_login(
        storage, connection, f"trinh-dien.quantri@{LEGACY_DOMAIN}", ADMIN_EMAIL, "admin", used,
        ("full_name", "Ban bầu cử mẫu", "Ban bầu cử"),
    ))
    connection.execute("UPDATE elections SET title=? WHERE id=? AND title=?",
                       (TITLE, LEGACY_ELECTION_ID, "Bầu đại diện thành viên · Mẫu trinh-dien"))
    connection.execute("UPDATE elections SET description=? WHERE id=? AND description=?", (
        DESCRIPTION, LEGACY_ELECTION_ID, "Đợt bầu trình diễn với cử tri và thông tin liên hệ minh họa. "
        "Mỗi cử tri trong danh sách có thể gửi một phiếu.",
    ))
    contacts = {}
    for index, (candidate_id, alias) in enumerate((
        ("phuong-linh", "linhtp"), ("minh-quan", "quanlm"), ("thao-nguyen", "nguyenvt"),
    ), 1):
        current = candidate_contact(storage, connection, LEGACY_ELECTION_ID, candidate_id)
        if current["contact_email"] == f"ungvien{index:02d}@{LEGACY_DOMAIN}":
            contacts[candidate_id] = {"contact_email": f"{alias}@{DOMAIN}"}
    store_candidate_contacts(storage, connection, LEGACY_ELECTION_ID, contacts)
    connection.execute("UPDATE audit SET actor=?,action='accounts.created' WHERE actor=? AND action=? AND subject=?",
                       (ACTOR, LEGACY_ACTOR, LEGACY_ACTION, LEGACY_ELECTION_ID))
    connection.execute("UPDATE audit SET actor=? WHERE actor=? AND action='election.created' AND subject=?",
                       (ACTOR, LEGACY_ACTOR, LEGACY_ELECTION_ID))
    return accounts


def find_audit(connection, actor: str, action: str, election_id: str):
    return connection.execute("SELECT reason FROM audit WHERE actor=? AND action=? AND subject=? ORDER BY id DESC LIMIT 1",
                              (actor, action, election_id)).fetchone()


def prepared_scope(connection):
    for election_id in (LEGACY_ELECTION_ID, ELECTION_ID):
        marker = find_audit(connection, ACTOR, PREPARED_ACTION, election_id)
        if marker:
            return election_id, marker["reason"]
    return None


def refresh_demo_portraits(storage, connection):
    shared = normalize_portrait(portrait_asset("voter.jpg"))
    for _, alias, _ in VOTERS:
        row = connection.execute(
            """SELECT u.id FROM users u JOIN voter_portraits p ON p.user_id=u.id
               WHERE u.email_key=? AND u.role='voter' AND EXISTS (
                   SELECT 1 FROM audit a WHERE a.actor=? AND a.action='account.bootstrapped' AND a.subject=u.id
               )""", (lookup_email_key(storage, f"vote.{alias}@{DOMAIN}"), ACTOR),
        ).fetchone()
        if row is not None and read_voter_portrait(storage, connection, row["id"]) == shared:
            updated = normalize_portrait(portrait_asset(f"voter-{alias}.jpg"))
            store_voter_portrait(storage, connection, row["id"], updated)
            audit(connection, ACTOR, "demo.portrait_refreshed", row["id"])


def rotation_files(path: Path) -> tuple[Path, Path]:
    return path.with_name(f".{path.name}.previous"), path.with_name(f".{path.name}.next")


def read_export(path: Path, provisioning_id: str, revision: str | None) -> tuple[bytes, dict]:
    try:
        with path.open("rb") as handle:
            encoded = handle.read(32_769)
        if len(encoded) > 32_768:
            raise ValueError("Credential file exceeds the expected size")
        document = json.loads(encoded)
    except (OSError, ValueError) as error:
        raise ValueError("Cần có tệp tài khoản đã cấp trong thư mục tai-khoan cạnh cơ sở dữ liệu.") from error
    if not isinstance(document, dict) or document.get("provisioning_id") != provisioning_id:
        raise ValueError("Tệp tài khoản thuộc một lần thiết lập khác.")
    if document.get("password_revision") != revision:
        raise ValueError("Tệp tài khoản không khớp với lần đổi mật khẩu đã ghi nhận.")
    return encoded, document


def committed_export(connection, path: Path, scope: tuple[str, str]) -> tuple[bytes, dict]:
    election_id, provisioning_id = scope
    marker = find_audit(connection, ACTOR, ROTATED_ACTION, election_id)
    revision = marker["reason"] if marker else None
    previous, staged = rotation_files(path)
    try:
        result = read_export(path, provisioning_id, revision)
    except ValueError:
        if not previous.is_file():
            raise
        result = read_export(previous, provisioning_id, revision)
        os.replace(previous, path)
    staged.unlink(missing_ok=True)
    previous.unlink(missing_ok=True)
    return result


def accounts_for_rotation(storage, connection, document: dict) -> list[tuple[dict, object]]:
    expected = {f"vote.{alias}@{DOMAIN}": "voter" for _, alias, _ in VOTERS}
    expected[ADMIN_EMAIL] = "admin"
    accounts = document.get("accounts")
    if not isinstance(accounts, list) or len(accounts) != len(expected):
        raise ValueError("Tệp cần chứa đủ tài khoản của đợt bầu đã thiết lập.")
    verified = []
    for account in accounts:
        email = account.get("email") if isinstance(account, dict) else None
        if not isinstance(email, str) or email not in expected or account.get("role") != expected[email]:
            raise ValueError("Tệp có tài khoản hoặc vai trò ngoài danh sách đã thiết lập.")
        role = expected.pop(email)
        email_key = lookup_email_key(storage, email)
        user = connection.execute(
            """SELECT u.id,u.status FROM users u WHERE u.email_key=? AND u.role=? AND EXISTS (
                SELECT 1 FROM audit a WHERE a.actor=? AND a.action='account.bootstrapped' AND a.subject=u.id
            )""", (email_key, role, ACTOR),
        ).fetchone()
        if user is None:
            raise ValueError("Danh sách tài khoản hiện tại khác với tài khoản đã thiết lập.")
        verified.append((account, user))
    return verified


def retained_activation(storage, connection, user, previous_code, moment: int) -> dict:
    user_id = user["id"]
    enrollment = connection.execute("SELECT code_hash,expires FROM enrollments WHERE user_id=?", (user_id,)).fetchone()
    if enrollment and enrollment["expires"] > moment:
        code = previous_code if isinstance(previous_code, str) and matches_activation_code(
            storage, user_id, previous_code, enrollment["code_hash"],
        ) else None
        return {"activation_code": code, "activation_expires_at": iso(enrollment["expires"])}

    active_device = connection.execute("SELECT 1 FROM devices WHERE user_id=? AND revoked IS NULL", (user_id,)).fetchone()
    if user["status"] == "active" and not active_device:
        code = activate_device_with_code(storage, connection, user_id)
        expires, = connection.execute("SELECT expires FROM enrollments WHERE user_id=?", (user_id,)).fetchone()
        return {"activation_code": code, "activation_expires_at": iso(expires)}
    return {"activation_code": None, "activation_expires_at": None}


def write_synced_file(storage, path: Path, content: bytes):
    storage.write_private_file(path, content)
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())


def rotate_account_passwords(storage, *, reissue_activation_codes: bool = False) -> Path:
    path = credentials_path(storage)
    previous, staged = rotation_files(path)
    started_export = False
    try:
        with storage.identity(write=True) as connection:
            scope = prepared_scope(connection)
            if scope is None:
                raise ValueError("Cần thiết lập bộ tài khoản trước khi đổi mật khẩu.")
            exported_bytes, document = committed_export(connection, path, scope)
            verified = accounts_for_rotation(storage, connection, document)
            used = {account["password"] for account, _ in verified if isinstance(account.get("password"), str)}
            for account, user in verified:
                moment = now()
                user_id = user["id"]
                password = new_demo_password(used)
                connection.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), user_id))
                connection.execute("DELETE FROM challenges WHERE user_id=?", (user_id,))
                connection.execute(
                    """UPDATE sessions SET revoked=? WHERE revoked IS NULL AND device_id IN (
                        SELECT id FROM devices WHERE user_id=?
                    )""", (moment, user_id),
                )
                if reissue_activation_codes and user["status"] == "active":
                    code = activate_device_with_code(storage, connection, user_id)
                    activation = activation_details(connection, user_id, account["email"], code)
                else:
                    activation = retained_activation(storage, connection, user, account.get("activation_code"), moment)
                account.update(password=password, **activation)
            document["password_revision"] = identifier()
            audit(connection, ACTOR, ROTATED_ACTION, scope[0], document["password_revision"])
            started_export = True
            write_synced_file(storage, previous, exported_bytes)
            write_synced_file(storage, staged, encoded_document(document))
            os.replace(staged, path)
    finally:
        if started_export:
            # The audit marker distinguishes a committed export from an interrupted replacement.
            with storage.identity(write=True) as connection:
                committed_export(connection, path, scope)
    return path


def create_participant_election(storage, duration_hours: int):
    moment = now()
    try:
        create_election(storage, Election(
            id=ELECTION_ID, title=TITLE, description=DESCRIPTION, opens_at=iso(moment - 60),
            closes_at=iso(moment + duration_hours * 3600), candidates=candidates(),
        ), ACTOR)
    except ApiError as error:
        if error.code != "election_exists":
            raise


def prepare_accounts(storage, duration_hours: int = 168) -> Path:
    if not 1 <= duration_hours <= 720:
        raise ValueError("Thời gian mở đợt bầu cần từ 1 đến 720 giờ.")
    path = credentials_path(storage)
    with storage.identity(write=True) as connection:
        scope = prepared_scope(connection)
        if scope:
            committed_export(connection, path, scope)
            refresh_demo_portraits(storage, connection)
            return path
        if path.exists():
            raise ValueError("Đã có tệp tài khoản tại vị trí lưu. Kiểm tra tệp trước khi thiết lập.")
        legacy = bool(find_audit(connection, LEGACY_ACTOR, LEGACY_ACTION, LEGACY_ELECTION_ID))
        if not legacy and (connection.execute("SELECT 1 FROM users LIMIT 1").fetchone() or connection.execute(
            "SELECT 1 FROM elections WHERE id<>? LIMIT 1", (ELECTION_ID,),
        ).fetchone()):
            raise ValueError("Cơ sở dữ liệu đã có tài khoản hoặc cuộc bầu riêng. Hãy chọn nơi lưu dữ liệu mới.")

    election_id = LEGACY_ELECTION_ID if legacy else ELECTION_ID
    if not legacy:
        create_participant_election(storage, duration_hours)
    with credential_file(storage, path) as write, storage.identity(write=True) as connection:
        scope = prepared_scope(connection)
        if scope:
            committed_export(connection, path, scope)
            refresh_demo_portraits(storage, connection)
            return path
        if path.exists():
            raise ValueError("Đã có tệp tài khoản tại vị trí lưu. Kiểm tra tệp trước khi thiết lập.")
        if legacy:
            accounts = prepare_legacy_logins(storage, connection)
            refresh_demo_portraits(storage, connection)
        else:
            if not find_audit(connection, ACTOR, "election.created", election_id) or connection.execute(
                "SELECT 1 FROM users LIMIT 1",
            ).fetchone():
                raise ValueError("Cơ sở dữ liệu đã thay đổi trong lúc thiết lập. Hãy kiểm tra và chạy lại.")
            accounts = new_logins(storage, connection)
        election = connection.execute("SELECT title,closes FROM elections WHERE id=?", (election_id,)).fetchone()
        provisioning_id = identifier()
        audit(connection, ACTOR, PREPARED_ACTION, election_id, provisioning_id)
        write({"provisioning_id": provisioning_id, "election_title": election["title"],
               "election_closes_at": iso(election["closes"]), "accounts": accounts})
    return path
