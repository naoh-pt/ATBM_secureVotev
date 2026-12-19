import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from backend.account_setup import (
    ACTOR, ROTATED_ACTION, prepare_accounts, rotate_account_passwords, rotation_files,
)
from backend.common import now
from backend.crypto import check_password
from backend.enrollment import activation_hash
from backend.identity_emails import lookup_email_key, remember_email
from backend.storage import Storage


class PasswordRotation(unittest.TestCase):
    def test_rotate_only_prepared_accounts_and_roll_back_failed_export_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = Storage(Path(directory) / "identity.sqlite3")
            storage.initialize()
            output = prepare_accounts(storage)
            initial = json.loads(output.read_bytes())
            active, expired, valid = initial["accounts"][:3]
            self.assertTrue(all(re.fullmatch(r"[A-Za-z0-9_-]{24}", item["password"])
                                for item in initial["accounts"]))
            moment = now()
            with storage.identity(write=True) as connection:
                active_id, expired_id, valid_id = [connection.execute(
                    "SELECT id FROM users WHERE email_key=?", (lookup_email_key(storage, item["email"]),),
                ).fetchone()["id"] for item in (active, expired, valid)]
                connection.execute("DELETE FROM enrollments WHERE user_id=?", (active_id,))
                connection.execute("UPDATE enrollments SET expires=? WHERE user_id=?", (moment - 1, expired_id))
                connection.execute(
                    "INSERT INTO devices (id,user_id,public_key,name,created) VALUES (?,?,?,?,?)",
                    ("device-id", active_id, b"fixture-key", "Registered Android", moment),
                )
                connection.execute(
                    """INSERT INTO sessions (id,device_id,access_hash,refresh_hash,access_expires,refresh_expires)
                       VALUES (?,?,?,?,?,?)""",
                    ("session-id", "device-id", "access-hash", "refresh-hash", moment + 3600, moment + 3600),
                )
                unrelated = remember_email(storage, connection, "ngoai-danh-sach@phongphieu.example")
                connection.execute(
                    "INSERT INTO users VALUES (?,?,?,?,?,?)",
                    ("other-user-id", unrelated, "", "unrelated-hash", "voter", "active"),
                )
                valid_enrollment = tuple(connection.execute("SELECT * FROM enrollments WHERE user_id=?", (valid_id,)).fetchone())
                eligibility = connection.execute("SELECT * FROM eligibility ORDER BY email_key").fetchall()

            self.assertEqual(rotate_account_passwords(storage), output)
            committed = output.read_bytes()
            updated = json.loads(committed)
            self.assertTrue(all(re.fullmatch(r"[A-Za-z0-9_-]{24}", item["password"])
                                for item in updated["accounts"]))
            self.assertEqual(len({item["password"] for item in updated["accounts"]}), len(updated["accounts"]))
            self.assertTrue({item["password"] for item in initial["accounts"]}.isdisjoint(
                item["password"] for item in updated["accounts"]
            ))
            fresh_active, fresh_expired, fresh_valid = updated["accounts"][:3]
            self.assertIsNone(fresh_active["activation_code"])
            self.assertTrue(fresh_expired["activation_code"] != expired["activation_code"])
            self.assertTrue(fresh_valid["activation_code"] == valid["activation_code"])
            self.assertEqual(fresh_valid["activation_expires_at"], valid["activation_expires_at"])
            with storage.identity() as connection:
                self.assertEqual(connection.execute("SELECT * FROM eligibility ORDER BY email_key").fetchall(), eligibility)
                active_device = connection.execute("SELECT public_key,revoked FROM devices WHERE id='device-id'").fetchone()
                self.assertEqual(tuple(active_device), (b"fixture-key", None))
                self.assertIsNotNone(connection.execute("SELECT revoked FROM sessions WHERE id='session-id'").fetchone()[0])
                self.assertEqual(tuple(connection.execute("SELECT * FROM enrollments WHERE user_id=?", (valid_id,)).fetchone()),
                                 valid_enrollment)
                regenerated = connection.execute("SELECT code_hash,expires FROM enrollments WHERE user_id=?", (expired_id,)).fetchone()
                self.assertTrue(regenerated["code_hash"] == activation_hash(storage, expired_id, fresh_expired["activation_code"]))
                self.assertGreater(regenerated["expires"], moment)
                self.assertEqual(connection.execute("SELECT password_hash FROM users WHERE id='other-user-id'").fetchone()[0],
                                 "unrelated-hash")
                hashes = {row["email_key"]: row["password_hash"] for row in connection.execute("SELECT email_key,password_hash FROM users")}
            for account in updated["accounts"]:
                self.assertTrue(check_password(account["password"], hashes[lookup_email_key(storage, account["email"])]))

            identity = storage.identity
            commit_failed = False

            @contextmanager
            def fail_commit_once(*, write=False):
                nonlocal commit_failed
                with identity(write=write) as connection:
                    yield connection
                    if write and not commit_failed and output.read_bytes() != committed:
                        commit_failed = True
                        raise sqlite3.OperationalError("Fixture commit failure")

            with patch.object(storage, "identity", fail_commit_once), self.assertRaises(sqlite3.OperationalError):
                rotate_account_passwords(storage)
            self.assertTrue(commit_failed)
            self.assertTrue(output.read_bytes() == committed)
            self.assertTrue(all(not artifact.exists() for artifact in rotation_files(output)))
            with storage.identity() as connection:
                self.assertTrue(hashes == {row["email_key"]: row["password_hash"]
                                           for row in connection.execute("SELECT email_key,password_hash FROM users")})
                events = connection.execute("SELECT COUNT(*) FROM audit WHERE actor=? AND action=?", (ACTOR, ROTATED_ACTION))
                self.assertEqual(events.fetchone()[0], 1)

            rotate_account_passwords(storage, reissue_activation_codes=True)
            reissued = json.loads(output.read_bytes())["accounts"]
            for account, prior in zip(reissued, updated["accounts"]):
                self.assertRegex(account["activation_code"], r"^[0-9A-HJKMNP-TV-Z]{8}$")
                self.assertNotEqual(account["activation_code"], prior["activation_code"])
            with storage.identity() as connection:
                self.assertIsNotNone(connection.execute("SELECT revoked FROM devices WHERE id='device-id'").fetchone()[0])
