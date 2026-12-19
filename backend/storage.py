import os
import secrets
import sqlite3
import warnings
from contextlib import closing, contextmanager
from pathlib import Path

from .identity_emails import initialize_identity_emails
from .profiles import migrate_legacy_profiles


IDENTITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS identity_emails (
    email_key TEXT PRIMARY KEY, email_envelope BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY, email_key TEXT NOT NULL UNIQUE REFERENCES identity_emails(email_key), full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('voter', 'admin')),
    status TEXT NOT NULL CHECK (status IN ('pending', 'active'))
);
CREATE TABLE IF NOT EXISTS enrollments (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    code_hash TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    public_key BLOB NOT NULL, name TEXT NOT NULL, created INTEGER NOT NULL,
    revoked INTEGER, UNIQUE (user_id, public_key)
);
CREATE TABLE IF NOT EXISTS device_login_grants (
    device_id TEXT PRIMARY KEY REFERENCES devices(id), grant_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS operator_sessions (
    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    password_version TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS voter_portraits (
    user_id TEXT PRIMARY KEY REFERENCES users(id), envelope BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS voter_profiles (
    user_id TEXT PRIMARY KEY REFERENCES users(id), envelope BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS voter_identity_documents (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    number_tag BLOB NOT NULL UNIQUE, number_envelope BLOB NOT NULL, photo_envelope BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS challenges (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    public_key BLOB NOT NULL, device_name TEXT NOT NULL, nonce BLOB NOT NULL,
    enrollment_hash TEXT, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, device_id TEXT NOT NULL REFERENCES devices(id),
    access_hash TEXT NOT NULL UNIQUE, refresh_hash TEXT NOT NULL UNIQUE,
    access_expires INTEGER NOT NULL, refresh_expires INTEGER NOT NULL, revoked INTEGER
);
CREATE TABLE IF NOT EXISTS spent_refresh_tokens (
    token_hash TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS elections (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
    opens INTEGER NOT NULL, closes INTEGER NOT NULL, candidates TEXT NOT NULL,
    encryption_public BLOB NOT NULL, results TEXT,
    CHECK (closes > opens)
);
CREATE TABLE IF NOT EXISTS election_ballot_styles (
    election_id TEXT PRIMARY KEY REFERENCES elections(id), style TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ballot_authorizations (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    election_id TEXT NOT NULL REFERENCES elections(id),
    id TEXT NOT NULL, nonce BLOB NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS candidate_portraits (
    election_id TEXT NOT NULL REFERENCES elections(id), candidate_id TEXT NOT NULL,
    jpeg BLOB NOT NULL, PRIMARY KEY (election_id, candidate_id)
);
CREATE TABLE IF NOT EXISTS candidate_contacts (
    election_id TEXT NOT NULL REFERENCES elections(id), candidate_id TEXT NOT NULL,
    envelope BLOB NOT NULL, PRIMARY KEY (election_id, candidate_id)
);
CREATE TABLE IF NOT EXISTS eligibility (
    election_id TEXT NOT NULL REFERENCES elections(id), email_key TEXT NOT NULL REFERENCES identity_emails(email_key),
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'ineligible')),
    reason TEXT NOT NULL, PRIMARY KEY (election_id, email_key)
);
CREATE TABLE IF NOT EXISTS submissions (
    election_id TEXT NOT NULL REFERENCES elections(id), user_id TEXT NOT NULL REFERENCES users(id),
    PRIMARY KEY (election_id, user_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS support (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    election_id TEXT REFERENCES elections(id), category TEXT NOT NULL, message TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'in_review', 'resolved')),
    resolution TEXT, created INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_device_request ON support(user_id)
    WHERE category='device' AND status IN ('open', 'in_review');
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
    subject TEXT NOT NULL, reason TEXT, created INTEGER NOT NULL
);
"""

BALLOT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ballots (
    election_id TEXT NOT NULL, receipt TEXT NOT NULL UNIQUE,
    wrapped_key BLOB NOT NULL, iv BLOB NOT NULL, ciphertext BLOB NOT NULL,
    PRIMARY KEY (election_id, receipt)
) WITHOUT ROWID;
"""

APPLICATION_ID = 0x53565632


class Storage:
    def __init__(self, identity_path: Path):
        self.identity_path = identity_path
        self.ballot_path = identity_path.with_name(f"{identity_path.stem}.ballots.sqlite3")
        self.key_path = identity_path.with_name(f"{identity_path.stem}.keys")
        self.profile_key_path = self.key_path / "account-profiles.key"
        self.identity_email_fingerprints = {}

    @classmethod
    def from_env(cls):
        default = Path(__file__).parent / "data" / "vote.sqlite3"
        return cls(Path(os.environ.get("VOTE_V2_DB_PATH") or default))

    def initialize(self):
        for path in (self.identity_path, self.ballot_path):
            if path.exists():
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
                    application_id = connection.execute("PRAGMA application_id").fetchone()[0]
                    has_schema = connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
                    if application_id != APPLICATION_ID and (application_id or has_schema):
                        raise ValueError("V2 cần cơ sở dữ liệu riêng. Hãy chọn đường dẫn mới bằng VOTE_V2_DB_PATH.")
        if self.identity_path.exists() != self.ballot_path.exists():
            raise ValueError("Cần khôi phục cả cơ sở dữ liệu tài khoản và hòm phiếu từ cùng một bản sao.")
        self.identity_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.key_path.mkdir(exist_ok=True, mode=0o700)
        for path, schema in ((self.identity_path, IDENTITY_SCHEMA), (self.ballot_path, BALLOT_SCHEMA)):
            if not path.exists():
                descriptor = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
                os.close(descriptor)
            with closing(sqlite3.connect(path, timeout=20, isolation_level=None)) as connection:
                if connection.execute("PRAGMA journal_mode = DELETE").fetchone()[0] != "delete":
                    raise RuntimeError("Cần chế độ rollback journal cho dữ liệu V2.")
                connection.executescript(f"BEGIN IMMEDIATE;{schema}PRAGMA application_id = {APPLICATION_ID};COMMIT;")
        with self.identity(write=True) as connection:
            migrated_emails = initialize_identity_emails(self, connection)
            portrait_key = self.key_path / "voter-portraits.key"
            if not portrait_key.exists() and not connection.execute("SELECT 1 FROM voter_portraits LIMIT 1").fetchone():
                self.write_private_file(portrait_key, secrets.token_bytes(32))
            if not self.profile_key_path.exists() and not connection.execute(
                "SELECT 1 FROM voter_profiles UNION ALL SELECT 1 FROM candidate_contacts "
                "UNION ALL SELECT 1 FROM voter_identity_documents LIMIT 1"
            ).fetchone():
                self.write_private_file(self.profile_key_path, secrets.token_bytes(32))
            migrate_legacy_profiles(self, connection)
        if migrated_emails:
            self.compact_after_email_migration()

    def compact_after_email_migration(self):
        try:
            with closing(sqlite3.connect(self.identity_path, timeout=1, isolation_level=None)) as connection:
                pending, _, _ = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if not pending and connection.execute("PRAGMA freelist_count").fetchone()[0]:
                    connection.execute("VACUUM")
                    pending, _, _ = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        except sqlite3.Error:
            pending = True
        if pending:
            warnings.warn("Identity migration committed; close other database connections and compact and checkpoint the database offline.", RuntimeWarning)

    @staticmethod
    @contextmanager
    def connect(path: Path, *, write: bool = False):
        connection = sqlite3.connect(path, timeout=20, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        if write:
            connection.execute("PRAGMA secure_delete = ON")
        try:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def identity(self, *, write: bool = False):
        return self.connect(self.identity_path, write=write)

    def ballots(self, *, write: bool = False):
        return self.connect(self.ballot_path, write=write)

    @contextmanager
    def voting(self):
        # Account state and the anonymous box must commit together.
        with closing(sqlite3.connect(self.identity_path.resolve().as_uri() + "?mode=rw",
                                     uri=True, timeout=20, isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("ATTACH DATABASE ? AS ballot_box", (self.ballot_path.resolve().as_uri() + "?mode=rw",))
            for schema in ("main", "ballot_box"):
                if connection.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0] != "delete":
                    raise RuntimeError("Không thể ghi phiếu nếu SQLite đang chạy ở chế độ WAL.")
                connection.execute(f"PRAGMA {schema}.synchronous = FULL")
            connection.execute("BEGIN IMMEDIATE")
            with connection:
                yield connection

    def write_key(self, election_id: str, purpose: str, encoded_key: bytes):
        path = self.key_path / f"{election_id}.{purpose}.pem"
        self.write_private_file(path, encoded_key)
        return path

    @staticmethod
    def write_private_file(path: Path, data: bytes):
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def read_key(self, election_id: str, purpose: str) -> bytes:
        return (self.key_path / f"{election_id}.{purpose}.pem").read_bytes()

    def voter_portrait_key(self) -> bytes:
        key = (self.key_path / "voter-portraits.key").read_bytes()
        if len(key) != 32:
            raise RuntimeError("Invalid voter portrait key")
        return key
