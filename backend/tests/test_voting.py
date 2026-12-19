import json
import secrets
import socket
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPCookieProcessor, ProxyHandler

import uvicorn
from Crypto.Cipher import AES, PKCS1_OAEP
from Crypto.Hash import SHA256
from Crypto.PublicKey import ECC, RSA
from Crypto.Signature import DSS
from PIL import Image

from backend.account_setup import activate_new_account
from backend.app import create_app
from backend.common import audit, iso, now, parse_time, secret_token
from backend.enrollment import activate_device_with_code
from backend.crypto import decode, encode, hash_password, token_hash
from backend.identity_emails import lookup_email_key, read_email, remember_email
from backend.media import normalize_portrait, store_voter_portrait
from backend.storage import Storage


ADMIN = "admin@phongphieu.example"
VOTER = "voter@phongphieu.example"
PASSWORD = "workgroup example 98"


def jpeg_fixture(width=400, height=320):
    output = BytesIO()
    image = Image.new("RGB", (width, height), "#24635b")
    metadata = Image.Exif()
    metadata[0x010e] = "Do not retain this metadata"
    image.save(output, format="JPEG", exif=metadata, comment=b"private comment")
    return encode(output.getvalue())


class VotingApiFixture(unittest.TestCase):
    DEMO_CONSOLE = False

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.storage = Storage(Path(cls.directory.name) / "test.sqlite3")
        cls.storage.initialize()
        cls.seed_identity()
        cls.socket = socket.socket()
        cls.socket.bind(("127.0.0.1", 0))
        address, port = cls.socket.getsockname()
        cls.base = f"http://{address}:{port}"
        cls.server = uvicorn.Server(uvicorn.Config(
            create_app(cls.storage, demo_console=cls.DEMO_CONSOLE), access_log=False, log_level="error",
        ))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={"sockets": [cls.socket]}, daemon=True)
        cls.thread.start()
        deadline = time.monotonic() + 10
        while not cls.server.started:
            if time.monotonic() > deadline or not cls.thread.is_alive():
                raise RuntimeError("Test API failed to start")
            time.sleep(0.01)

    @classmethod
    def seed_identity(cls):
        with cls.storage.identity(write=True) as connection:
            email_key = remember_email(cls.storage, connection, ADMIN)
            connection.execute("INSERT INTO users (id,email_key,full_name,password_hash,role,status) VALUES (?,?,?,?,?,?)",
                               ("admin", email_key, "Admin", hash_password(PASSWORD), "admin", "active"))
            cls.admin_code = activate_device_with_code(cls.storage, connection, "admin")

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(10)
        cls.socket.close()
        cls.directory.cleanup()

    def call(self, method, path, body=None, access=None, expected=200, *,
             prefix="/api", origin=None, browser=None, ballot_version=None):
        headers = {"Content-Type": "application/json"}
        if ballot_version is not None:
            headers["X-Vote-Ballot-Version"] = ballot_version
        if access:
            headers["Authorization"] = f"Bearer {access}"
        if origin is None and prefix == "/operator/api" and method in {"POST", "PUT"}:
            origin = self.base
        if origin:
            headers["Origin"] = origin
        body = {} if body is None and method in {"POST", "PUT", "PATCH"} else body
        encoded = json.dumps(body).encode() if body is not None else None
        request = Request(self.base + prefix + path, data=encoded, headers=headers, method=method)
        opener = browser or build_opener(ProxyHandler({}))
        try:
            timeout = 90 if method == "POST" and path.endswith("/elections") else 20
            response = opener.open(request, timeout=timeout)
        except HTTPError as error:
            response = error
        with response:
            payload = json.load(response)
            self.assertIn(response.status, expected if isinstance(expected, tuple) else (expected,), payload)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            return payload

    def web_login(self, email=ADMIN):
        browser = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        self.call("POST", "/login", {"email": email, "password": PASSWORD}, prefix="/operator/api", browser=browser)
        return browser

    def login(self, email, key, code=None, replay=False, password=PASSWORD):
        body = {"email": email, "password": password, "device_public_key": encode(key.public_key().export_key(format="DER")),
                "device_name": "Android QA"}
        if code:
            body["enrollment_code"] = code
        challenge = self.call("POST", "/auth/challenge", body)
        signature = DSS.new(key, "fips-186-3", encoding="der").sign(SHA256.new(decode(challenge["nonce"])))
        proof = {"challenge_id": challenge["challenge_id"], "signature": encode(signature)}
        session = self.call("POST", "/auth/verify", proof)
        if not hasattr(self, "device_keys"):
            self.device_keys = {}
        self.device_keys[session["access_token"]] = key
        if replay:
            self.call("POST", "/auth/verify", proof, expected=401)
        return session

    def sign_ballot(self, path, envelope, access, *, challenge=None):
        authorization = challenge or self.call("POST", path + "/ballot-authorization", access=access)
        challenge_id = authorization["challenge_id"]
        components = b"".join(decode(envelope[field], maximum=1552) for field in ("wrapped_key", "iv", "ciphertext"))
        election_id = path.rsplit("/", 1)[-1]
        prefix = f"secure-vote-cast-v1\0{election_id}\0{challenge_id}\0".encode()
        message = prefix + decode(authorization["nonce"]) + SHA256.new(components).digest()
        signature = DSS.new(self.device_keys[access], "fips-186-3", encoding="der").sign(SHA256.new(message))
        return {**envelope, "authorization": {"challenge_id": challenge_id, "signature": encode(signature)}}

    def cast_ballot(self, path, envelope, access, **options):
        return self.call("POST", path + "/ballots", self.sign_ballot(path, envelope, access), access, **options)

    def assert_database_has_no_plaintext_emails(self, *emails):
        paths = (self.storage.identity_path, self.storage.identity_path.with_name(self.storage.identity_path.name + "-wal"))
        for path in paths:
            if path.exists():
                raw = path.read_bytes()
                for email in emails:
                    self.assertFalse(email.encode() in raw, f"{path.name} retained a plaintext account address")


class RegistrationApproval(VotingApiFixture):
    DEMO_CONSOLE = True

    def test_web_approval_issues_a_code_without_an_election(self):
        prefix = "/operator/api"
        browser = self.web_login()
        portrait = jpeg_fixture()
        identity_photo = jpeg_fixture(width=480, height=300)
        fields = {"email": VOTER, "password": PASSWORD, "full_name": "New voter", "portrait": portrait,
                  "citizen_id": "001234567890", "identity_photo": identity_photo}
        for required in ("citizen_id", "identity_photo"):
            self.call("POST", "/auth/register", {key: value for key, value in fields.items() if key != required},
                      expected=422)
        self.call("POST", "/auth/register", {**fields, "citizen_id": "00123456789x"}, expected=422)
        invalid_photo = self.call("POST", "/auth/register", {**fields, "identity_photo": "AA"}, expected=422)
        self.assertEqual(invalid_photo["error"]["code"], "invalid_identity_photo")
        self.call("POST", "/auth/register", fields, expected=201)
        self.assertEqual(self.call("GET", "/dashboard", prefix=prefix, browser=browser)["elections"], [])
        self.call("GET", "/registrations", expected=401, prefix=prefix)
        voter, = self.call("GET", "/registrations", prefix=prefix, browser=browser)["voters"]
        self.assertEqual(voter["email"], VOTER)
        self.assertTrue(voter["has_portrait"])
        self.assertNotIn("citizen_id", voter)
        rejected_email = "nickname@phongphieu.example"
        duplicate = self.call("POST", "/auth/register", {**fields, "email": rejected_email}, expected=409)
        email_conflict = self.call("POST", "/auth/register", {**fields, "citizen_id": "001234567891"}, expected=409)
        self.assertEqual(duplicate, email_conflict)
        alerts = self.call("GET", "/registrations", prefix=prefix, browser=browser)["identity_conflicts"]
        self.assertEqual([(row["account_email"], row["attempts"]) for row in alerts], [(VOTER, 1)])
        self.assertNotIn(fields["citizen_id"], json.dumps(alerts))
        path = f"/registrations/{voter['id']}"
        profile = self.call("GET", path + "/profile", prefix=prefix, browser=browser)
        self.assertEqual(profile["full_name"], fields["full_name"])
        self.assertEqual(profile["citizen_id"], fields["citizen_id"])
        with browser.open(self.base + prefix + path + "/portrait", timeout=10) as photo:
            self.assertEqual(photo.headers.get_content_type(), "image/jpeg")
            self.assertEqual(photo.headers["Cache-Control"], "no-store")
            self.assertEqual(photo.read(), normalize_portrait(portrait))
        self.call("GET", path + "/identity-photo", expected=401, prefix=prefix)
        with browser.open(self.base + prefix + path + "/identity-photo", timeout=10) as photo:
            self.assertEqual(photo.headers.get_content_type(), "image/jpeg")
            self.assertEqual(photo.headers["Cache-Control"], "no-store")
            self.assertEqual(photo.read(), normalize_portrait(identity_photo))
        reason = {"reason": "Verified through the enrollment desk"}
        self.call("POST", path + "/approve", reason, expected=401, prefix=prefix)
        self.call("POST", path + "/approve", reason, expected=403, prefix=prefix,
                  browser=browser, origin="https://test-client.example")
        activation = self.call("POST", path + "/approve", reason, prefix=prefix, browser=browser)
        self.assertRegex(activation["activation_code"], r"^[0-9A-HJKMNP-TV-Z]{8}$")
        self.assertEqual(activation["email"], VOTER)
        self.assertIn("activation_expires_at", activation)
        self.call("POST", path + "/approve", reason, expected=409, prefix=prefix, browser=browser)
        session = self.login(VOTER, ECC.generate(curve="P-256"), activation["activation_code"], replay=True)
        self.assertEqual(session["user"]["status"], "active")
        self.assertNotIn("citizen_id", self.call("GET", "/auth/profile", access=session["access_token"]))
        self.call("GET", f"/admin/voters/{voter['id']}/identity-photo", access=session["access_token"], expected=403)
        self.call("POST", "/auth/register", {**fields, "email": rejected_email}, expected=409)
        self.assertEqual(self.call("GET", "/registrations", prefix=prefix, browser=browser)["voters"], [])
        with self.storage.identity() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM eligibility LIMIT 1").fetchone())
            self.assertIsNone(connection.execute("SELECT 1 FROM identity_emails WHERE email_key=?",
                                                 (lookup_email_key(self.storage, rejected_email),)).fetchone())
            record = connection.execute("SELECT * FROM voter_identity_documents").fetchone()
            self.assertEqual(len(record["number_tag"]), 32)
            self.assertNotIn(fields["citizen_id"].encode(), record["number_envelope"])
            self.assertNotIn(normalize_portrait(identity_photo), record["photo_envelope"])
        self.assertNotIn(fields["citizen_id"].encode(), self.storage.identity_path.read_bytes())

        race_fields = {key: value for key, value in fields.items() if key != "portrait"}
        race_fields["citizen_id"] = "001234567892"

        def register_one(index):
            email = f"parallel-{index}@phongphieu.example"
            return self.call("POST", "/auth/register", {**race_fields, "email": email}, expected=(201, 409))

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(register_one, range(2))
        self.assertEqual(sum(result.get("status") == "pending" for result in (first, second)), 1)
        pending, = self.call("GET", "/registrations", prefix=prefix, browser=browser)["voters"]
        self.assertFalse(pending["has_portrait"])


class VotingFlow(VotingApiFixture):
    DEMO_CONSOLE = True

    def test_registry_device_recovery_encrypted_ballot_and_publication(self):
        admin_session = self.login(ADMIN, ECC.generate(curve="P-256"), self.admin_code, replay=True)
        admin = admin_session["access_token"]
        browser = self.web_login()
        self.assertFalse(admin_session["user"]["has_portrait"])
        self.assertEqual(admin_session["user"]["full_name"], "Admin")
        with self.storage.identity() as connection:
            legacy_admin = connection.execute("SELECT full_name FROM users WHERE id='admin'").fetchone()
        self.assertEqual(legacy_admin["full_name"], "")
        self.call("GET", "/auth/profile/portrait", access=admin, expected=404)
        portrait = jpeg_fixture()
        contact_email = "candidate-private@phongphieu.example"
        contact_phone = "+84 901 010 101"
        candidates = [{"id": "a", "name": "Nguyễn An", "description": "A", "experience": "Community facilitator",
                       "platform": "Hold accessible sessions", "contact_email": contact_email, "contact_phone": contact_phone},
                      {"id": "b", "name": "Trần Bình", "affiliation": "B", "description": "B", "portrait": portrait}]
        election_payload = {
            "id": "qa-election", "title": "Election", "description": "Description",
            "opens_at": iso(now() + 600), "closes_at": iso(now() + 1800), "candidates": candidates,
        }
        missing_portrait = self.call("POST", "/admin/elections", election_payload, admin, expected=422)
        self.assertEqual(missing_portrait["error"]["code"], "portrait_required")
        candidates[0]["portrait"] = portrait
        election = self.call("POST", "/elections", election_payload, expected=201, prefix="/operator/api", browser=browser)
        election_id = election["id"]
        admin_path = f"/admin/elections/{election_id}"
        election_path = f"/elections/{election_id}"
        self.assertTrue(election["candidates"][0]["has_portrait"])
        self.assertNotIn("portrait", election["candidates"][0])
        self.assertEqual(election["candidates"][0]["experience"], "Community facilitator")
        self.assertEqual(self.call("GET", election_path)["candidates"][0]["platform"], "Hold accessible sessions")
        for result in (election, self.call("GET", election_path), self.call("GET", "/admin/elections", access=admin)):
            self.assertNotIn("contact_email", json.dumps(result))
            self.assertNotIn("contact_phone", json.dumps(result))
        candidate_profile_path = admin_path + "/candidates/a/profile"
        self.call("GET", candidate_profile_path, expected=401)
        self.assertEqual(self.call("GET", candidate_profile_path, access=admin),
                         {"contact_email": contact_email, "contact_phone": contact_phone})
        with self.storage.identity() as connection:
            contact_record = connection.execute("SELECT envelope FROM candidate_contacts WHERE election_id=? AND candidate_id='a'",
                                                (election_id,)).fetchone()
            public_candidates = connection.execute("SELECT candidates FROM elections WHERE id=?", (election_id,)).fetchone()["candidates"]
        self.assertNotIn(contact_email.encode(), contact_record["envelope"])
        self.assertNotIn(contact_phone.encode(), contact_record["envelope"])
        self.assertNotIn("contact_email", public_candidates)
        self.assertNotIn("contact_phone", public_candidates)
        public_portrait = self.call("GET", election_path + "/candidates/b/portrait")["portrait"]
        self.assert_sanitized_portrait(public_portrait)

        # A legacy election can have candidates with IDs and no portrait rows.
        with self.storage.identity(write=True) as connection:
            connection.execute("DELETE FROM candidate_portraits WHERE election_id=? AND candidate_id='a'", (election_id,))
        for field in ("experience", "platform", "contact_email", "contact_phone"):
            candidates[0].pop(field)
        for person in candidates:
            person.pop("portrait")
        updated = self.call("PUT", election_path, election_payload, prefix="/operator/api", browser=browser)
        self.assertFalse(updated["candidates"][0]["has_portrait"])
        self.assertTrue(updated["candidates"][1]["has_portrait"])
        self.assertEqual(updated["candidates"][0]["experience"], "Community facilitator")
        self.assertEqual(self.call("GET", candidate_profile_path, access=admin)["contact_email"], contact_email)
        self.call("GET", election_path + "/candidates/a/portrait", expected=404)
        candidates[1] = {"id": "c", "name": "Lê Cường", "description": "C"}
        self.call("PUT", admin_path, election_payload, admin, expected=422)
        self.assertEqual(self.call("GET", election_path + "/candidates/b/portrait")["portrait"], public_portrait)
        candidates[1]["portrait"] = portrait
        candidates[0].update({"contact_email": None, "contact_phone": " ", "platform": None})
        updated = self.call("PUT", admin_path, election_payload, admin)
        self.assertIsNone(updated["candidates"][0]["platform"])
        self.assertEqual(self.call("GET", candidate_profile_path, access=admin), {"contact_email": None, "contact_phone": None})
        self.call("GET", election_path + "/candidates/b/portrait", expected=404)
        self.assert_sanitized_portrait(self.call("GET", election_path + "/candidates/c/portrait")["portrait"])
        with self.storage.identity(write=True) as connection:
            connection.execute("UPDATE elections SET opens=? WHERE id=?", (now() - 30, election_id))

        approval = {"email": VOTER, "eligibility": "approved", "reason": "Roster checked outside the voting system"}
        self.call("PUT", election_path + "/eligibility", approval, prefix="/operator/api", browser=browser)
        entries = self.call("GET", election_path + "/eligibility", prefix="/operator/api", browser=browser)["voters"]
        self.assertEqual(entries[0]["status"], "unregistered")
        self.assertFalse(entries[0]["has_portrait"])

        profile_details = {"phone": "+84 915 123 456", "birth_date": "1991-02-09", "affiliation": "QA Region"}
        registration = {"email": VOTER, "password": PASSWORD, "full_name": "Member", "citizen_id": "009876543210",
                        "identity_photo": jpeg_fixture(width=480, height=300), **profile_details}
        oversized = self.call("POST", "/auth/register", {**registration, "portrait": jpeg_fixture(width=1025)}, expected=422)
        self.assertEqual(oversized["error"]["code"], "invalid_portrait")
        invalid_birth_date = self.call("POST", "/auth/register", {**registration, "portrait": portrait, "birth_date": "9999-01-01"}, expected=422)
        self.assertEqual(invalid_birth_date["error"]["code"], "invalid_birth_date")
        self.call("POST", "/auth/register", {**registration, "email": VOTER.upper()}, expected=201)
        duplicate = self.call("POST", "/auth/register", {**registration, "portrait": portrait}, expected=409)
        self.assertEqual(duplicate["error"]["code"], "account_exists")
        old_key = ECC.generate(curve="P-256")
        public_key = encode(old_key.public_key().export_key(format="DER"))
        password_proof = {"email": VOTER, "password": PASSWORD}
        challenge = {**password_proof, "device_public_key": public_key}
        failure = self.call("POST", "/auth/challenge", challenge, expected=403)
        self.assertEqual(failure["error"]["code"], "account_pending")
        self.call("POST", "/support", {**password_proof, "category": "device", "message": "New device"}, expected=409)
        self.call("GET", "/auth/profile", expected=401)
        self.call("GET", "/auth/profile/portrait", expected=401)
        voter_ref = self.call("GET", "/registrations", prefix="/operator/api", browser=browser)["voters"][0]
        voter_id = voter_ref["id"]
        admin_profile_path = f"/admin/voters/{voter_id}/profile"
        admin_profile = self.call("GET", admin_profile_path, access=admin)
        self.assertEqual({field: admin_profile[field] for field in profile_details}, profile_details)
        for result in (self.call("GET", "/admin/voters", access=admin), self.call("GET", admin_path + "/eligibility", access=admin)):
            self.assertFalse(set(profile_details).intersection(result["voters"][0]))
        with self.storage.identity() as connection:
            profile = connection.execute("SELECT u.full_name,p.envelope FROM users u JOIN voter_profiles p ON p.user_id=u.id WHERE u.id=?",
                                         (voter_id,)).fetchone()
        self.assertEqual(profile["full_name"], "")
        for value in (*profile_details.values(), "Member"):
            self.assertNotIn(value.encode(), profile["envelope"])

        self.call("POST", admin_path + "/publish", access=admin, expected=409)

        support_id = self.call("POST", "/support", {"email": VOTER, "password": PASSWORD, "election_id": election_id,
                                                  "category": "eligibility", "message": "Please verify my registration."}, expected=201)["id"]
        self.call("PUT", f"/admin/support/{support_id}", {"status": "resolved", "resolution": "Roster checked."}, admin)
        support = self.call("POST", "/support/status", {"email": VOTER.upper(), "password": PASSWORD})["requests"][0]
        self.assertEqual(support["status"], "resolved")
        admin_support = self.call("GET", "/admin/support", access=admin)["requests"][0]
        self.assertEqual(admin_support["full_name"], "Member")
        self.assertEqual(admin_support["email"], VOTER)

        approval_result = self.call("POST", f"/registrations/{voter_id}/approve", {"reason": "Verified identity"},
                                    prefix="/operator/api", browser=browser)
        activation_code = approval_result["activation_code"]
        self.assertRegex(activation_code, r"^[0-9A-HJKMNP-TV-Z]{8}$")
        with self.storage.identity(write=True) as connection:
            connection.execute("UPDATE enrollments SET expires=? WHERE user_id=?", (now() - 1, voter_id))
        self.call("POST", "/auth/challenge", {**challenge, "enrollment_code": activation_code}, expected=403)
        with self.storage.identity(write=True) as connection:
            connection.execute("UPDATE enrollments SET expires=? WHERE user_id=?", (now() + 3600, voter_id))
        enrolled = self.login(VOTER, old_key, activation_code[:4].lower() + " " + activation_code[4:].lower(), replay=True)
        self.call("POST", "/auth/challenge", {
            **password_proof, "enrollment_code": activation_code,
            "device_public_key": encode(ECC.generate(curve="P-256").public_key().export_key(format="DER")),
        }, expected=403)
        voter = enrolled["access_token"]
        self.call("GET", candidate_profile_path, access=voter, expected=403)
        self.call("GET", admin_profile_path, access=voter, expected=403)
        self.call("GET", "/auth/profile/portrait", access=voter, expected=404)
        self.call("PUT", "/auth/profile", {"portrait": portrait}, voter)
        owner_portrait = self.call("GET", "/auth/profile/portrait", access=voter)["portrait"]
        self.assertEqual(self.call("GET", f"/admin/voters/{voter_id}/portrait", access=admin)["portrait"], owner_portrait)
        self.assert_sanitized_portrait(owner_portrait)
        with self.storage.identity() as connection:
            envelope = connection.execute("SELECT envelope FROM voter_portraits WHERE user_id=?", (voter_id,)).fetchone()["envelope"]
        self.assertNotIn(decode(owner_portrait, maximum=120 * 1024), envelope)
        self.assertEqual(self.call("PUT", "/auth/profile", {"full_name": "Member QA"}, voter)["email"], VOTER)
        self.assertEqual(self.call("PUT", "/auth/profile", {"portrait": portrait}, voter)["full_name"], "Member QA")
        changed_profile = self.call("PUT", "/auth/profile", {"phone": None, "affiliation": "Changed Region"}, voter)
        self.assertEqual(changed_profile["role"], "voter")
        self.assertEqual(changed_profile["status"], "active")
        self.assertFalse(set(profile_details).intersection(changed_profile))
        self.call("PUT", "/auth/profile", {"email": "other@phongphieu.example"}, voter, expected=422)
        owner_profile = self.call("GET", "/auth/profile", access=voter)
        self.assertEqual(owner_profile["email"], VOTER)
        self.assertEqual(owner_profile["birth_date"], profile_details["birth_date"])
        self.assertEqual(owner_profile["affiliation"], "Changed Region")
        self.assertIsNone(owner_profile["phone"])
        with self.storage.identity() as connection:
            refreshed_photo = connection.execute("SELECT envelope FROM voter_portraits WHERE user_id=?", (voter_id,)).fetchone()["envelope"]
        self.assertNotEqual(refreshed_photo[:12], envelope[:12])
        self.assertEqual(self.call("GET", election_path, access=voter)["eligibility"], "approved")

        self.assertFalse(self.call("GET", election_path, access=voter)["vote_submitted"])
        envelope = encrypt_ballot(election, None)
        self.call("POST", election_path + "/ballots", envelope, expected=401)
        self.call("POST", election_path + "/ballots", envelope, admin, expected=403)
        self.call("POST", election_path + "/ballots", {**envelope, "sender": VOTER}, voter, expected=422)
        self.call("POST", election_path + "/ballots", {**envelope, "ciphertext": "a"}, voter, expected=422)
        self.assertFalse(self.call("GET", election_path, access=voter)["vote_submitted"])
        prefix = "/operator/api"
        message = {**password_proof, "category": "device", "message": "Phone has failed"}
        device_request = self.call("POST", "/support", message, expected=201)
        duplicate = self.call("POST", "/support", message, expected=201)
        self.assertTrue(duplicate["already_open"])
        self.assertEqual(duplicate["id"], device_request["id"])
        request_path = "/support/" + device_request["id"]
        self.call("GET", "/support", expected=401, prefix=prefix)
        requests = self.call("GET", "/support", prefix=prefix, browser=browser)["requests"]
        self.assertEqual(requests[0]["id"], device_request["id"])
        self.assertEqual(requests[0]["email"], VOTER)
        self.call("PUT", request_path, {"status": "in_review", "resolution": "Identity check scheduled"},
                  prefix=prefix, browser=browser)
        reissue = {"reason": "Identity verified through the enrollment desk", "identity_verified": True}
        self.call("POST", request_path + "/reissue", {**reissue, "identity_verified": False},
                  expected=422, prefix=prefix, browser=browser)
        old_challenge = self.call("POST", "/auth/challenge", challenge)
        old_signature = DSS.new(old_key, "fips-186-3", encoding="der").sign(SHA256.new(decode(old_challenge["nonce"])))
        recovered_code = self.call("POST", request_path + "/reissue", reissue, prefix=prefix, browser=browser)["activation_code"]
        self.call("POST", request_path + "/reissue", reissue, prefix=prefix, browser=browser, expected=409)
        self.call("POST", "/auth/verify", {"challenge_id": old_challenge["challenge_id"], "signature": encode(old_signature)}, expected=401)
        self.call("GET", "/auth/me", access=voter, expected=401)
        self.call("POST", "/auth/refresh", {"refresh_token": enrolled["refresh_token"]}, expected=401)
        self.call("POST", election_path + "/ballots", envelope, voter, expected=401)
        device_status = self.call("POST", "/support/status", password_proof)["requests"][0]
        self.assertEqual(device_status["status"], "resolved")
        self.assertNotIn(recovered_code, json.dumps(device_status))
        new_key = ECC.generate(curve="P-256")
        enrolled = self.login(VOTER, new_key, recovered_code)
        voter = enrolled["access_token"]
        self.assertFalse(self.call("GET", election_path, access=voter)["vote_submitted"])

        missing = self.call("POST", election_path + "/ballots", envelope, voter, expected=409)
        self.assertEqual(missing["error"]["code"], "ballot_auth_required")
        challenge = self.call("POST", election_path + "/ballot-authorization", access=voter)
        signed = self.sign_ballot(election_path, envelope, voter, challenge=challenge)
        modified = {**encrypt_ballot(election, "a"), "authorization": signed["authorization"]}
        changed = self.call("POST", election_path + "/ballots", modified, voter, expected=409)
        self.assertEqual(changed["error"]["code"], "invalid_ballot_authorization")
        with self.storage.identity(write=True) as connection:
            connection.execute("UPDATE ballot_authorizations SET expires=? WHERE id=?", (now() - 1, challenge["challenge_id"]))
        expired = self.call("POST", election_path + "/ballots", signed, voter, expected=409)
        self.assertEqual(expired["error"]["code"], "invalid_ballot_authorization")
        signed = self.sign_ballot(election_path, envelope, voter)
        previous = signed
        signed = self.sign_ballot(election_path, envelope, voter)
        self.call("POST", election_path + "/ballots", previous, voter, expected=409)
        self.assertFalse(self.call("GET", election_path, access=voter)["vote_submitted"])

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = [pool.submit(self.call, "POST", election_path + "/ballots", signed, voter) for _ in range(2)]
            accepted, duplicate = sorted((response.result() for response in responses), key=lambda item: item["status"])
        self.assertEqual(duplicate, {"status": "already_submitted", "election_id": election_id})
        self.assertRegex(accepted["receipt"], r"^[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}$")
        self.assertEqual(accepted["election_title"], election["title"])
        self.assertLessEqual(abs(parse_time(accepted["received_at"]) - now()), 10)
        public_receipt = {key: value for key, value in accepted.items() if key != "received_at"}
        self.assertTrue(self.call("GET", election_path, access=voter)["vote_submitted"])
        self.assertEqual(self.call("GET", election_path + "/ballots/" + accepted["receipt"]), public_receipt)
        typed_receipt = accepted["receipt"].lower().replace("-", "%20")
        self.assertEqual(self.call("GET", election_path + "/ballots/" + typed_receipt), public_receipt)
        self.call("GET", election_path + "/ballots/" + accepted["receipt"], access=voter, expected=400)
        with self.storage.identity() as connection:
            self.assertEqual([row[1] for row in connection.execute("PRAGMA table_info(submissions)")], ["election_id", "user_id"])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ballot_authorizations").fetchone()[0], 0)
        with self.storage.ballots() as connection:
            self.assertEqual([row[1] for row in connection.execute("PRAGMA table_info(ballots)")],
                             ["election_id", "receipt", "wrapped_key", "iv", "ciphertext"])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ballots").fetchone()[0], 1)
        self.assertNotIn(voter_id.encode(), self.storage.ballot_path.read_bytes())
        self.assertNotIn(accepted["receipt"].encode(), self.storage.identity_path.read_bytes())

        renewed = self.call("POST", f"/admin/voters/{voter_id}/recover", reissue, admin)["activation_code"]
        new_key = ECC.generate(curve="P-256")
        enrolled = self.login(VOTER, new_key, renewed)
        voter = enrolled["access_token"]
        self.assertTrue(self.call("GET", election_path, access=voter)["vote_submitted"])
        self.assertEqual(self.call("POST", election_path + "/ballots", encrypt_ballot(election, "a"), voter), duplicate)
        second_email = "second@phongphieu.example"
        with self.storage.identity(write=True) as connection:
            _, second_code = activate_new_account(self.storage, connection, second_email, "voter", hash_password(PASSWORD),
                                                 {"full_name": "Second"}, None, "test")
        second = self.login(second_email, ECC.generate(curve="P-256"), second_code)
        self.call("POST", election_path + "/ballots", envelope, second["access_token"], expected=403)
        self.call("PUT", admin_path + "/eligibility", {**approval, "email": second_email}, admin)
        self.cast_ballot(election_path, encrypt_ballot(election, "a"), second["access_token"])
        roster = self.call("GET", election_path + "/eligibility", prefix=prefix, browser=browser)["voters"]
        self.assertEqual({entry["email"] for entry in roster if entry["vote_submitted"]}, {VOTER, second_email})
        self.call("PUT", election_path + "/eligibility", {**approval, "eligibility": "ineligible"},
                  prefix=prefix, browser=browser, expected=409)

        refresh = enrolled["refresh_token"]
        rotated = self.call("POST", "/auth/refresh", {"refresh_token": refresh})
        self.call("POST", "/auth/refresh", {"refresh_token": refresh}, expected=401)
        self.call("GET", "/auth/me", access=rotated["access_token"], expected=401)
        self.assertIsNone(self.call("GET", election_path)["results"])

        self.call("POST", election_path + "/close", access=admin, expected=401, prefix="/operator/api")
        dashboard = self.call("GET", "/dashboard", prefix="/operator/api", browser=browser)
        dashboard_election = next(item for item in dashboard["elections"] if item["id"] == election_id)
        self.assertEqual(dashboard_election["received"], 2)
        self.assertEqual(dashboard_election["eligible"], 2)
        closed = self.call("POST", election_path + "/close", prefix="/operator/api", browser=browser)
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(self.call("POST", election_path + "/ballots", envelope, second["access_token"]), duplicate)
        results = self.call("POST", election_path + "/publish", prefix="/operator/api", browser=browser)["results"]
        self.assertEqual(results["total_ballots"], 2)
        self.assertEqual(results["valid_ballots"], 2)
        self.assertEqual(results["blank_ballots"], 1)
        self.assertEqual(results["invalid_ballots"], 0)
        self.assertEqual(sum(entry["votes"] for entry in results["candidates"]), 1)
        self.assertEqual(self.call("GET", election_path)["results"], results)
        self.assertEqual(self.call("POST", admin_path + "/publish", access=admin)["results"], results)
        self.call("GET", "/admin/audit", access=second["access_token"], expected=403)
        audit_entries = self.call("GET", "/admin/audit", access=admin)["events"]
        self.assertTrue(any(entry["actor"] == ADMIN and entry["action"] == "eligibility.approved"
                            and entry["subject"] == f"{election_id}:{VOTER}" for entry in audit_entries))
        serialized_audit = json.dumps(audit_entries)
        self.assertNotIn(accepted["receipt"], serialized_audit)
        self.assertIn("voter.profile_viewed", serialized_audit)
        self.assertIn("candidate.contact_viewed", serialized_audit)
        for value in (*profile_details.values(), contact_email, contact_phone):
            self.assertNotIn(value, serialized_audit)

        with self.storage.identity() as connection:
            email_key = lookup_email_key(self.storage, VOTER)
            self.assertRegex(email_key, r"^[0-9a-f]{64}$")
            self.assertEqual(read_email(self.storage, connection, email_key), VOTER)
            self.assertEqual(connection.execute("SELECT email_key FROM users WHERE id=?", (voter_id,)).fetchone()["email_key"], email_key)
            self.assertEqual(connection.execute("SELECT status FROM eligibility WHERE election_id=? AND email_key=?",
                                                (election_id, email_key)).fetchone()["status"], "approved")
            self.assertTrue(all("@" not in entry["actor"] and "@" not in entry["subject"]
                                for entry in connection.execute("SELECT actor,subject FROM audit")))
        self.assert_database_has_no_plaintext_emails(ADMIN, VOTER, second_email, contact_email)

        voter = self.login(VOTER, new_key)["access_token"]
        changed_password = "workgroup changed 80"
        self.call("POST", "/auth/password", {"current_password": PASSWORD, "new_password": changed_password}, voter)
        self.call("GET", "/auth/me", access=voter, expected=401)
        self.call("POST", "/support/status", {"email": VOTER, "password": PASSWORD}, expected=401)
        voter = self.login(VOTER, new_key, password=changed_password)["access_token"]
        self.assertEqual(self.call("GET", "/auth/me", access=voter)["full_name"], "Member QA")

        portrait_key = self.storage.key_path / "voter-portraits.key"
        profile_key = self.storage.profile_key_path
        key_backup = {key: key.read_bytes() for key in (portrait_key, profile_key)}
        for key in key_backup:
            key.unlink()
        try:
            self.storage.initialize()
            self.assertFalse(portrait_key.exists())
            self.assertFalse(profile_key.exists())
            failure = self.call("GET", "/auth/profile/portrait", access=voter, expected=503)
            self.assertEqual(failure["error"]["code"], "portrait_unavailable")
            failure = self.call("GET", "/auth/profile", access=voter, expected=503)
            self.assertEqual(failure["error"]["code"], "profile_unavailable")
            self.assertEqual(self.call("GET", election_path + "/ballots/" + accepted["receipt"]), public_receipt)
            self.assertTrue(self.call("GET", "/auth/me", access=voter)["has_portrait"])
        finally:
            for key, data in key_backup.items():
                self.storage.write_private_file(key, data)

    def test_operator_login_and_device_returning_modes(self):
        prefix = "/operator/api"
        email = "new-admin@phongphieu.example"
        self.call("GET", "/accounts", prefix=prefix, expected=401)
        self.call("POST", "/login", {"email": ADMIN, "password": "invalid-password"}, prefix=prefix, expected=401)
        browser = self.web_login()
        self.call("POST", "/accounts/reissue", {"email": ADMIN, "reason": "Should fail", "identity_verified": True}, browser=browser,
                  prefix=prefix, expected=403, origin="https://test-client.example")
        created = self.call("POST", "/admins", {"email": email, "full_name": "Admin QA", "password": PASSWORD},
                            expected=201, prefix=prefix, browser=browser)
        self.assertIn(email, [item["email"] for item in self.call("GET", "/accounts", prefix=prefix, browser=browser)["accounts"]])
        key = ECC.generate(curve="P-256")
        first = self.login(email, key, created["activation_code"])
        self.assertEqual(first["user"]["role"], "admin")
        device = {"email": email, "device_grant": first["device_grant"]}
        password_challenge = self.call("POST", "/auth/returning-device", {**device, "password": PASSWORD})
        self.assertNotIn("access_token", password_challenge)
        password_signature = DSS.new(key, "fips-186-3", encoding="der").sign(SHA256.new(decode(password_challenge["nonce"])))
        password_session = self.call("POST", "/auth/verify", {"challenge_id": password_challenge["challenge_id"],
                                                             "signature": encode(password_signature)})
        device["device_grant"] = password_session["device_grant"]
        self.assertEqual(password_session["user"]["id"], first["user"]["id"])
        self.call("POST", "/auth/returning-device", {**device, "device_grant": secret_token(), "password": PASSWORD}, expected=403)
        challenge = self.call("POST", "/auth/returning-device", device)
        signature = DSS.new(key, "fips-186-3", encoding="der").sign(SHA256.new(decode(challenge["nonce"])))
        biometric_session = self.call("POST", "/auth/verify", {"challenge_id": challenge["challenge_id"], "signature": encode(signature)})
        self.assertEqual(biometric_session["user"]["id"], first["user"]["id"])
        self.call("GET", "/auth/me", access=password_session["access_token"], expected=401)
        again = self.call("POST", "/accounts/reissue", {"email": email, "reason": "Replacing test device", "identity_verified": True},
                          prefix=prefix, browser=browser)
        self.call("GET", "/auth/me", access=first["access_token"], expected=401)
        self.call("POST", "/auth/returning-device", {**device, "device_grant": biometric_session["device_grant"], "password": PASSWORD}, expected=403)
        second = self.login(email, ECC.generate(curve="P-256"), again["activation_code"])
        self.assertEqual(second["user"]["id"], first["user"]["id"])
        self.call("POST", "/logout", prefix=prefix, browser=browser)
        self.call("GET", "/dashboard", prefix=prefix, browser=browser, expected=401)

    def test_selected_voters_are_approved_atomically_when_election_is_created(self):
        prefix = "/operator/api"
        browser = self.web_login()
        selected_email = "initial-selection@example.test"
        another_email = "initial-not-selected@example.test"
        with self.storage.identity(write=True) as connection:
            selected_id, _ = activate_new_account(
                self.storage, connection, selected_email, "voter", hash_password(PASSWORD),
                {"full_name": "Selected voter"}, None, "qa",
            )
            activate_new_account(self.storage, connection, another_email, "voter", hash_password(PASSWORD),
                                 {"full_name": "Another voter"}, None, "qa")
        self.call("GET", "/voters", prefix=prefix, expected=401)
        voters = self.call("GET", "/voters", prefix=prefix, browser=browser)["voters"]
        self.assertIn(selected_email, {voter["email"] for voter in voters})
        self.assertTrue(all(voter["role"] == "voter" and voter["status"] == "active" for voter in voters))
        photo = jpeg_fixture()
        payload = {"id": "initial-roster", "title": "Initial roster", "description": "Test initial roster",
                   "opens_at": iso(now() + 900), "closes_at": iso(now() + 1800),
                   "candidates": [{"name": name, "description": "Public profile", "portrait": photo}
                                  for name in ("First candidate", "Second candidate")]}
        failed = self.call("POST", "/elections", {**payload, "eligible_voter_ids": [selected_id, "admin"]},
                           prefix=prefix, browser=browser, expected=422)
        self.assertEqual(failed["error"]["code"], "invalid_eligible_voter")
        self.call("GET", "/elections/initial-roster", expected=404)
        self.call("POST", "/elections", {**payload, "eligible_voter_ids": [selected_id, selected_id]},
                  prefix=prefix, browser=browser, expected=201)
        path = "/elections/initial-roster/eligibility"
        roster = {voter["email"]: voter["eligibility"] for voter in
                  self.call("GET", path, prefix=prefix, browser=browser)["voters"]}
        self.assertEqual(roster[selected_email], "approved")
        self.assertEqual(roster[another_email], "pending")
        self.call("PUT", path, {"email": another_email, "eligibility": "approved", "reason": "Roster update"},
                  prefix=prefix, browser=browser)
        dashboard = self.call("GET", "/dashboard", prefix=prefix, browser=browser)
        election = next(item for item in dashboard["elections"] if item["id"] == "initial-roster")
        self.assertEqual(election["eligible"], 2)

    def test_voter_candidates_use_an_explicit_public_portrait_snapshot(self):
        prefix = "/operator/api"
        browser = self.web_login()
        original = normalize_portrait(jpeg_fixture())
        with self.storage.identity(write=True) as connection:
            voter_id, _ = activate_new_account(
                self.storage, connection, "candidate-voter@example.test", "voter", hash_password(PASSWORD),
                {"full_name": "Candidate Voter", "affiliation": "Community", "phone": "+12025550123"}, original, "qa",
            )
        self.call("GET", "/candidate-sources", prefix=prefix, expected=401)
        sources = self.call("GET", "/candidate-sources", prefix=prefix, browser=browser)["voters"]
        source = next(voter for voter in sources if voter["id"] == voter_id)
        self.assertEqual(source["affiliation"], "Community")
        self.assertTrue(source["has_portrait"])
        self.assertNotIn("phone", source)

        first = {"id": "known", "voter_id": voter_id, "name": source["full_name"], "description": "About the candidate"}
        second = {"id": "manual", "name": "Manual candidate", "description": "About the candidate", "portrait": jpeg_fixture()}
        payload = {"id": "voter-candidates", "title": "Candidate snapshots", "description": "Snapshot test",
                   "opens_at": iso(now() + 900), "closes_at": iso(now() + 1800)}
        self.call("POST", "/elections", {**payload, "candidates": [first, second]},
                  prefix=prefix, browser=browser, expected=422)
        selected = {**first, "use_voter_portrait": True}
        duplicate = {**second, "voter_id": voter_id}
        self.call("POST", "/elections", {**payload, "candidates": [selected, duplicate]},
                  prefix=prefix, browser=browser, expected=422)
        created = self.call("POST", "/elections", {**payload, "candidates": [selected, second]},
                            prefix=prefix, browser=browser, expected=201)
        self.assertEqual(created["candidates"][0]["voter_id"], voter_id)

        path = "/elections/" + created["id"]
        self.assertNotIn("voter_id", self.call("GET", path)["candidates"][0])
        photo_path = path + "/candidates/known/portrait"
        self.assertEqual(decode(self.call("GET", photo_path)["portrait"], maximum=120 * 1024), original)
        with self.storage.identity(write=True) as connection:
            store_voter_portrait(self.storage, connection, voter_id, normalize_portrait(jpeg_fixture(width=320)))
        edited = self.call("PUT", path, {**payload, "candidates": [first, second]}, prefix=prefix, browser=browser)
        self.assertEqual(edited["candidates"][0]["voter_id"], voter_id)
        self.assertEqual(decode(self.call("GET", photo_path)["portrait"], maximum=120 * 1024), original)

    def assert_sanitized_portrait(self, portrait):
        raw = decode(portrait, maximum=120 * 1024)
        with Image.open(BytesIO(raw), formats=["JPEG"]) as image:
            self.assertLessEqual(max(image.size), 720)
            self.assertEqual(len(image.getexif()), 0)
            self.assertNotIn("comment", image.info)


class PreparedAccountAliases(VotingApiFixture):
    LEGACY_ADMIN = "trinh-dien.quantri@demo.phongphieu.example"
    LEGACY_VOTERS = tuple(f"trinh-dien.cutri{index:02d}@demo.phongphieu.example" for index in range(1, 11))
    LEGACY_ELECTION = "demo-bau-dai-dien-trinh-dien"
    LEGACY_OPERATOR = "operator.seed-demo-accounts"
    VOTER_ID = "legacy-voter-1"

    @classmethod
    def seed_identity(cls):
        fixture_users = [("legacy-admin", cls.LEGACY_ADMIN, "admin")]
        fixture_users.extend((f"legacy-voter-{index}", email, "voter") for index, email in enumerate(cls.LEGACY_VOTERS, 1))
        password_hash = hash_password(PASSWORD)
        with cls.storage.identity(write=True) as connection:
            for user_id, email, role in fixture_users:
                email_key = remember_email(cls.storage, connection, email)
                connection.execute("INSERT INTO users (id,email_key,full_name,password_hash,role,status) VALUES (?,?,?,?,?,?)",
                                   (user_id, email_key, f"Old {role}", password_hash, role, "active"))
                audit(connection, cls.LEGACY_OPERATOR, "account.bootstrapped", user_id)
            cls.admin_code = "ABCD-EFGH-JKMP"
            connection.execute("INSERT INTO enrollments VALUES (?,?,?)", ("legacy-admin", token_hash(cls.admin_code), now() + 7200))
            cls.voter_code = activate_device_with_code(cls.storage, connection, cls.VOTER_ID)

    def test_prepared_aliases_keep_existing_rights_and_rotate_credentials(self):
        from backend.account_setup import prepare_accounts

        old_admin = self.login(self.LEGACY_ADMIN, ECC.generate(curve="P-256"), self.admin_code.lower().replace("-", " "))
        old_voter_email = self.LEGACY_VOTERS[0]
        old_voter = self.login(old_voter_email, ECC.generate(curve="P-256"), self.voter_code)
        admin_access = old_admin["access_token"]
        voter_access = old_voter["access_token"]

        portrait = jpeg_fixture()
        election = self.call("POST", "/admin/elections", {
            "id": self.LEGACY_ELECTION, "title": "Legacy fixture", "description": "Fixture",
            "opens_at": iso(now() - 30), "closes_at": iso(now() + 1_800),
            "candidates": [{"id": "a", "name": "Nguyễn An", "description": "A", "portrait": portrait},
                           {"id": "b", "name": "Trần Bình", "description": "B", "portrait": portrait}],
        }, admin_access, expected=201)
        with self.storage.identity(write=True) as connection:
            audit(connection, self.LEGACY_OPERATOR, "demo.accounts_provisioned", self.LEGACY_ELECTION)
        admin_election = f"/admin/elections/{self.LEGACY_ELECTION}"
        election_path = f"/elections/{self.LEGACY_ELECTION}"
        for address in self.LEGACY_VOTERS:
            self.call("PUT", admin_election + "/eligibility", {
                "email": address, "eligibility": "approved", "reason": "Verified on fixture roster",
            }, admin_access)

        support = self.call("POST", "/support", {
            "email": old_voter_email, "password": PASSWORD, "category": "device",
            "message": "Need to enroll a replacement device", "election_id": self.LEGACY_ELECTION,
        }, expected=201)
        ballot = encrypt_ballot(election, "a")
        accepted = self.cast_ballot(election_path, ballot, voter_access)
        public_receipt = {key: value for key, value in accepted.items() if key != "received_at"}

        credentials_file = prepare_accounts(self.storage)
        prepared = json.loads(credentials_file.read_text(encoding="utf-8"))
        accounts = {account["email"]: account for account in prepared["accounts"]}
        self.assertEqual(len(accounts), 11)
        with self.storage.identity() as connection:
            row = connection.execute("SELECT email_key FROM users WHERE id=?", (self.VOTER_ID,)).fetchone()
            new_voter_email = read_email(self.storage, connection, row["email_key"])
            self.assertIsNone(connection.execute("SELECT 1 FROM users WHERE email_key=?",
                                                 (lookup_email_key(self.storage, old_voter_email),)).fetchone())
        self.assertNotEqual(old_voter_email, new_voter_email)
        self.assertTrue(all(email.endswith("@bophieu.com") for email in accounts))
        self.call("GET", "/auth/me", access=voter_access, expected=401)
        self.call("POST", "/auth/refresh", {"refresh_token": old_voter["refresh_token"]}, expected=401)
        self.call("POST", "/support/status", {"email": old_voter_email, "password": PASSWORD}, expected=401)
        self.call("POST", "/support/status", {"email": new_voter_email, "password": PASSWORD}, expected=401)

        voter = accounts[new_voter_email]
        voter_session = self.login(new_voter_email, ECC.generate(curve="P-256"), voter["activation_code"], password=voter["password"])
        self.assertEqual(voter_session["user"]["id"], self.VOTER_ID)
        self.assertEqual(voter_session["user"]["email"], new_voter_email)
        new_access = voter_session["access_token"]
        detail = self.call("GET", election_path, access=new_access)
        self.assertEqual(detail["eligibility"], "approved")
        self.assertTrue(detail["vote_submitted"])
        duplicate = self.call("POST", election_path + "/ballots", ballot, new_access)
        self.assertEqual(duplicate["status"], "already_submitted")
        self.assertEqual(self.call("GET", election_path + "/ballots/" + accepted["receipt"]), public_receipt)
        history = self.call("POST", "/support/status", {"email": new_voter_email, "password": voter["password"]})["requests"]
        self.assertEqual([item["id"] for item in history], [support["id"]])

        admin = accounts["quantri@bophieu.com"]
        admin_session = self.login(admin["email"], ECC.generate(curve="P-256"), admin["activation_code"], password=admin["password"])
        self.assertEqual(admin_session["user"]["id"], "legacy-admin")
        roster = self.call("GET", admin_election + "/eligibility", access=admin_session["access_token"])["voters"]
        included = next(entry for entry in roster if entry["id"] == self.VOTER_ID)
        self.assertEqual(included["email"], new_voter_email)
        self.assertEqual(included["eligibility"], "approved")
        self.assertNotIn(old_voter_email, {entry["email"] for entry in roster})
        self.assert_database_has_no_plaintext_emails(self.LEGACY_ADMIN, *self.LEGACY_VOTERS, *accounts)


def encrypt_ballot(election, candidate_id):
    key, iv = secrets.token_bytes(32), secrets.token_bytes(12)
    aes = AES.new(key, AES.MODE_GCM, nonce=iv)
    aes.update(f"secure-vote-ballot-v2:{election['id']}".encode())
    plaintext = json.dumps({"candidate_id": candidate_id}).encode().ljust(192, b" ")
    ciphertext, tag = aes.encrypt_and_digest(plaintext)
    rsa = PKCS1_OAEP.new(RSA.import_key(decode(election["encryption_key"])), hashAlgo=SHA256)
    return {"iv": encode(iv), "wrapped_key": encode(rsa.encrypt(key)), "ciphertext": encode(ciphertext + tag)}
