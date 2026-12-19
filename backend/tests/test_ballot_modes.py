import json
import secrets
from collections import Counter

from Crypto.Cipher import AES, PKCS1_OAEP
from Crypto.Hash import SHA256
from Crypto.PublicKey import ECC, RSA

from backend.account_setup import activate_new_account
from backend.ballot_rules import CONFIDENCE_LEVELS, summarize_ranking
from backend.common import iso, now
from backend.crypto import decode, encode, hash_password
from test_voting import PASSWORD, VotingApiFixture, encrypt_ballot, jpeg_fixture


def seal_choices(election, choices):
    key, iv = secrets.token_bytes(32), secrets.token_bytes(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=iv)
    cipher.update(f"secure-vote-ballot-v3:{election['id']}".encode())
    plaintext = json.dumps({"candidate_ids": choices}, separators=(",", ":")).encode().ljust(1536, b" ")
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)
    rsa = PKCS1_OAEP.new(RSA.import_key(decode(election["encryption_key"])), hashAlgo=SHA256)
    return {"iv": encode(iv), "wrapped_key": encode(rsa.encrypt(key)), "ciphertext": encode(ciphertext + tag)}


class BallotModes(VotingApiFixture):
    DEMO_CONSOLE = True

    @classmethod
    def seed_identity(cls):
        super().seed_identity()
        cls.voters = []
        password_hash = hash_password(PASSWORD)
        with cls.storage.identity(write=True) as connection:
            for index in range(9):
                email = f"mode-voter-{index}@example.test"
                user_id, code = activate_new_account(
                    cls.storage, connection, email, "voter", password_hash, {"full_name": f"Voter {index}"}, None, "test"
                )
                cls.voters.append((email, user_id, code))
        cls.opinion_voters = cls.voters[4:]
        cls.voters = cls.voters[:4]

    def election_payload(self, title, style, assignments):
        picture = jpeg_fixture()
        return {
            "title": title, "description": "Fixture for multiple ballot modes",
            "opens_at": iso(now() + 900), "closes_at": iso(now() + 3600),
            "ballot": style, "eligible_voter_ids": [voter[1] for voter in self.voters],
            "candidates": [
                {"id": candidate, "name": f"Candidate {candidate}", "description": "Fixture",
                 "portrait": picture, **({"position_id": position} if position else {})}
                for candidate, position in assignments.items()
            ],
        }

    def test_multiple_seats_and_positions_keep_ballot_counts_independent(self):
        browser = self.web_login()
        operator = {"prefix": "/operator/api", "browser": browser}
        tokens = [self.login(email, ECC.generate(curve="P-256"), code)["access_token"] for email, _, code in self.voters]

        committee = self.election_payload("Committee", {"mode": "committee", "seats": 2},
                                          {"a": None, "b": None, "c": None, "d": None})
        missing_groups = self.election_payload("Missing group", {"mode": "positions", "positions": [
            {"id": "chair", "title": "Chair"}, {"id": "secretary", "title": "Secretary"}]},
            {"a": "chair", "b": "chair"})
        self.assertEqual(self.call("POST", "/elections", missing_groups, expected=422, **operator)["error"]["code"],
                         "invalid_positions")
        self.assertEqual(self.call("POST", "/elections", {**committee, "ballot": {"mode": "committee", "seats": 5}},
                                   expected=422, **operator)["error"]["code"], "invalid_seats")

        election = self.call("POST", "/elections", committee, expected=201, **operator)
        path = "/elections/" + election["id"]
        self.assertEqual(election["ballot"]["seats"], 2)
        editor = {key: value for key, value in committee.items() if key not in ("ballot", "eligible_voter_ids")}
        self.call("PUT", path, editor, expected=409, **operator)
        self.call("PUT", path, {**editor, "ballot": {"mode": "committee", "seats": 3}}, **operator)
        election = self.call("PUT", path, {**editor, "ballot": committee["ballot"]}, **operator)
        self.open(election)
        self.assertEqual(self.call("POST", path + "/ballots", encrypt_ballot(election, "a"), tokens[0], expected=409)["error"]["code"],
                         "ballot_update_required")
        self.assertFalse(self.call("GET", path, access=tokens[0])["vote_submitted"])

        for token, choices in zip(tokens, [["a", "b"], ["a", "c"], ["d", "d"], []]):
            accepted = self.cast_ballot(path, seal_choices(election, choices), token)
            self.assertEqual(accepted["status"], "accepted")
            receipt = self.call("GET", path + "/ballots/" + accepted["receipt"])
            self.assertEqual(receipt["status"], "accepted")
        already = self.call("POST", path + "/ballots", seal_choices(election, ["d"]), tokens[0])
        self.assertEqual(already["status"], "already_submitted")
        result = self.publish(election, operator)
        self.assertEqual((result["total_ballots"], result["valid_ballots"], result["invalid_ballots"], result["blank_ballots"]),
                         (4, 3, 1, 1))
        counts = result["contests"][0]
        self.assertEqual(counts["elected_candidate_ids"], ["a"])
        self.assertEqual(set(counts["tied_candidate_ids"]), {"b", "c"})
        self.assertEqual(counts["pending_seats"], 1)

        positions = {"mode": "positions", "positions": [{"id": "chair", "title": "Chair"},
                                                       {"id": "secretary", "title": "Secretary"}]}
        assignments = {"a": "chair", "b": "chair", "c": "secretary", "d": "secretary"}
        multi = self.call("POST", "/elections", self.election_payload("Two positions", positions, assignments),
                          expected=201, **operator)
        self.assertEqual({entry["id"]: entry["position_id"] for entry in multi["candidates"]}, assignments)
        self.open(multi)
        path = "/elections/" + multi["id"]
        for token, choices in zip(tokens, [["a", "c"], ["b"], ["a", "b"], []]):
            self.cast_ballot(path, seal_choices(multi, choices), token)

        result = self.publish(multi, operator)
        self.assertEqual((result["total_ballots"], result["valid_ballots"], result["invalid_ballots"], result["blank_ballots"]),
                         (4, 3, 1, 1))
        chair, secretary = result["contests"]
        self.assertEqual(chair["blank_ballots"], 1)
        self.assertEqual(set(chair["tied_candidate_ids"]), {"a", "b"})
        self.assertEqual(secretary["blank_ballots"], 2)
        self.assertEqual(secretary["elected_candidate_ids"], ["c"])
        self.assertEqual({row["candidate_id"]: row["votes"] for row in result["candidates"]},
                         {"a": 1, "b": 1, "c": 1, "d": 0})
        with self.storage.ballots() as connection:
            records = connection.execute(
                "SELECT length(ciphertext),length(iv) FROM ballots WHERE election_id=?", (multi["id"],)).fetchall()
            self.assertEqual([tuple(record) for record in records], [(1552, 12)] * 4)

    def open(self, election):
        with self.storage.identity(write=True) as connection:
            connection.execute("UPDATE elections SET opens=? WHERE id=?", (now() - 20, election["id"]))

    def publish(self, election, operator):
        path = "/elections/" + election["id"]
        self.call("POST", path + "/publish", expected=409, **operator)
        self.call("POST", path + "/close", **operator)
        result = self.call("POST", path + "/publish", **operator)["results"]
        self.assertEqual(self.call("GET", path)["results"], result)
        return result

    def test_opinions_confidence_and_ranked_ballots(self):
        operator = {"prefix": "/operator/api", "browser": self.web_login()}
        client = {"ballot_version": "4"}
        tokens = [self.login(email, ECC.generate(curve="P-256"), code)["access_token"]
                  for email, _, code in self.opinion_voters]
        base = self.election_payload("Example", {"mode": "poll"}, {})
        base["eligible_voter_ids"] = [voter[1] for voter in self.opinion_voters]
        poll_choices = [{"id": "yes", "name": "Phương án A"}, {"id": "no", "name": "Phương án B"}]
        invalid = {**base, "candidates": [poll_choices[0], {"name": "phương án a"}]}
        self.assertEqual(self.call("POST", "/elections", invalid, expected=422, **operator)["error"]["code"], "duplicate_options")

        cases = [
            ("poll", poll_choices, [["yes"], ["yes"], ["no"], [], ["yes", "no"]]),
            ("confidence", [{"id": str(i), "name": name} for i, name in enumerate(CONFIDENCE_LEVELS)],
             [["0"], ["1"], ["2"], [], ["unknown"]]),
            ("ranked", [{"id": candidate_id, "name": candidate_id, "description": "Candidate", "portrait": jpeg_fixture()}
                        for candidate_id in ("a", "b", "c")],
             [["a", "b"], ["a"], ["b", "a"], ["b"], ["c", "b"]]),
        ]
        for mode, choices, ballots in cases:
            with self.subTest(mode=mode):
                election = self.call("POST", "/elections", {**base, "ballot": {"mode": mode}, "candidates": choices},
                                     expected=201, **operator)
                self.assertEqual([choice["has_portrait"] for choice in election["candidates"]],
                                 [mode == "ranked"] * len(choices))
                self.open(election)
                path = "/elections/" + election["id"]
                old = self.call("POST", path + "/ballots", seal_choices(election, ballots[0]), tokens[0], expected=409)
                self.assertEqual(old["error"]["code"], "ballot_update_required")
                self.assertFalse(self.call("GET", path, access=tokens[0])["vote_submitted"])
                for token, choices_on_ballot in zip(tokens, ballots):
                    submission = self.cast_ballot(path, seal_choices(election, choices_on_ballot), token, **client)
                    self.assertEqual(submission["status"], "accepted")
                result = self.publish(election, operator)
                if mode == "ranked":
                    self.assertEqual(result["ranked"]["winner_id"], "b")
                    rounds = result["ranked"]["rounds"]
                    self.assertEqual(rounds[0]["eliminated_candidate_id"], "c")
                    self.assertEqual(rounds[1]["candidates"], [
                        {"candidate_id": "a", "votes": 2}, {"candidate_id": "b", "votes": 3}])
                else:
                    self.assertEqual((result["response_ballots"], result["blank_ballots"], result["invalid_ballots"]), (3, 1, 1))
                    expected = [2, 1] if mode == "poll" else [1, 1, 1]
                    self.assertEqual([count["votes"] for count in result["candidates"]], expected)
                    self.assertNotIn("contests", result)

    def test_ranking_reports_exhausted_but_leaves_elimination_tie_unresolved(self):
        result = summarize_ranking(("a", "b", "c"), Counter({("a",): 2, ("b",): 2, ("c",): 1}))
        self.assertEqual(result["status"], "tie")
        self.assertEqual(result["tied_candidate_ids"], ["a", "b"])
        self.assertIsNone(result["winner_id"])
        self.assertEqual(result["rounds"][1]["exhausted_ballots"], 1)
        first_round_tie = summarize_ranking(("a", "b", "c"), Counter({("a",): 2, ("b",): 1, ("c",): 1}))
        self.assertEqual(first_round_tie["tied_candidate_ids"], ["b", "c"])
        self.assertEqual(len(first_round_tie["rounds"]), 1)
