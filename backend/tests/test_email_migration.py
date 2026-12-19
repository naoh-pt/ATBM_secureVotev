import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from backend.storage import Storage


LEGACY_ADMIN = "chair-legacy@migration.example"
LEGACY_VOTER = "voter-legacy@migration.example"
ROSTER_ONLY = "roster-legacy@migration.example"


# Relevant tables from the last schema with plaintext email columns. Keep this
# fixture independent of the current schema so it exercises initialization.
LEGACY_SCHEMA = """
CREATE TABLE users (
    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL, role TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE elections (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
    opens INTEGER NOT NULL, closes INTEGER NOT NULL, candidates TEXT NOT NULL,
    blind_public BLOB NOT NULL, encryption_public BLOB NOT NULL, results TEXT
);
CREATE TABLE eligibility (
    election_id TEXT NOT NULL REFERENCES elections(id), email TEXT NOT NULL,
    status TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY (election_id, email)
);
CREATE TABLE issuance (
    election_id TEXT NOT NULL REFERENCES elections(id), user_id TEXT NOT NULL REFERENCES users(id),
    blinded BLOB NOT NULL, signature BLOB NOT NULL, PRIMARY KEY (election_id, user_id)
);
CREATE TABLE devices (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    public_key BLOB NOT NULL, name TEXT NOT NULL, created INTEGER NOT NULL,
    revoked INTEGER, UNIQUE (user_id, public_key)
);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, device_id TEXT NOT NULL REFERENCES devices(id),
    access_hash TEXT NOT NULL UNIQUE, refresh_hash TEXT NOT NULL UNIQUE,
    access_expires INTEGER NOT NULL, refresh_expires INTEGER NOT NULL, revoked INTEGER
);
CREATE TABLE support (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
    election_id TEXT REFERENCES elections(id), category TEXT NOT NULL, message TEXT NOT NULL,
    status TEXT NOT NULL, resolution TEXT, created INTEGER NOT NULL
);
CREATE TABLE audit (
    id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
    subject TEXT NOT NULL, reason TEXT, created INTEGER NOT NULL
);
"""


def create_legacy_identity(path):
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(LEGACY_SCHEMA)
        connection.executemany("INSERT INTO users VALUES (?,?,?,?,?,?)", [
            ("admin-id", LEGACY_ADMIN, "Legacy chair", "admin-hash-fixture", "admin", "active"),
            ("voter-id", LEGACY_VOTER, "Legacy voter", "voter-hash-fixture", "voter", "active"),
        ])
        connection.execute("INSERT INTO elections VALUES (?,?,?,?,?,?,?,?,?)", (
            "test-election", "Old election", "Fixture", 1, 2, "[]", b"blind-public-fixture",
            b"encryption-public-fixture", None,
        ))
        connection.executemany("INSERT INTO eligibility VALUES (?,?,?,?)", [
            ("test-election", LEGACY_VOTER, "approved", "Checked roster"),
            ("test-election", ROSTER_ONLY, "pending", "Awaiting registration"),
        ])
        connection.execute("INSERT INTO issuance VALUES (?,?,?,?)", (
            "test-election", "voter-id", b"issued-blinded-fixture", b"issued-signature-fixture",
        ))
        connection.execute("INSERT INTO devices VALUES (?,?,?,?,?,?)", (
            "device-id", "voter-id", b"device-public-fixture", "QA device", 1, None,
        ))
        connection.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)", (
            "session-id", "device-id", "access-hash-fixture", "refresh-hash-fixture", 2, 3, None,
        ))
        connection.execute("INSERT INTO support VALUES (?,?,?,?,?,?,?,?)", (
            "support-id", "voter-id", "test-election", "eligibility", "Please check my entry", "open", None, 1,
        ))
        connection.execute("INSERT INTO audit VALUES (?,?,?,?,?,?)", (
            1, LEGACY_ADMIN, "eligibility.approved", f"test-election:{LEGACY_VOTER}", "Checked roster", 1,
        ))


class StorageVersion(unittest.TestCase):
    def test_v1_data_is_refused_without_changing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "legacy.sqlite3")
            create_legacy_identity(storage.identity_path)
            before = storage.identity_path.read_bytes()
            self.assertIn(LEGACY_VOTER.encode(), before)
            with self.assertRaisesRegex(ValueError, "VOTE_V2_DB_PATH"):
                storage.initialize()
            self.assertEqual(storage.identity_path.read_bytes(), before)
            self.assertFalse(storage.ballot_path.exists())
            self.assertFalse(storage.key_path.exists())

    def test_voting_transaction_rolls_back_both_databases(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "vote.sqlite3")
            storage.initialize()
            with storage.identity(write=True) as connection:
                connection.execute("INSERT INTO identity_emails VALUES (?,?)", ("mail-key", b"email-envelope"))
                connection.execute("INSERT INTO users VALUES (?,?,?,?,?,?)",
                                   ("voter", "mail-key", "", "password-hash", "voter", "active"))
                connection.execute("INSERT INTO elections VALUES (?,?,?,?,?,?,?,?)",
                                   ("election", "Title", "Description", 1, 2, "[]", b"public-key", None))
            with self.assertRaisesRegex(RuntimeError, "Interrupted"):
                with storage.voting() as connection:
                    connection.execute("INSERT INTO submissions VALUES ('election','voter')")
                    connection.execute("INSERT INTO ballot_box.ballots VALUES (?,?,?,?,?)",
                                       ("election", "RECEI-PT000", b"key", b"iv", b"ciphertext"))
                    raise RuntimeError("Interrupted")
            with storage.identity() as identity, storage.ballots() as ballots:
                self.assertEqual(identity.execute("SELECT COUNT(*) FROM submissions").fetchone()[0], 0)
                self.assertEqual(ballots.execute("SELECT COUNT(*) FROM ballots").fetchone()[0], 0)
