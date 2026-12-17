"""Phase 2 tests: Auth, password hashing, RBAC, and organisation/engagement isolation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from audit_agent.platform.auth import AuthService, hash_password, verify_password
from audit_agent.platform.db import PlatformDB


class TestPlatformPhase2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = PlatformDB(Path(self._tmp.name) / "platform.sqlite3")
        self.auth = AuthService(self.db)
        self.auth.seed_default_users_and_orgs()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scrypt_password_hashing(self) -> None:
        hashed = hash_password("SecurePass#99")
        self.assertTrue(hashed.startswith("pbkdf2_sha256$"))
        self.assertTrue(verify_password("SecurePass#99", hashed))
        self.assertFalse(verify_password("WrongPass", hashed))

    def test_login_session_and_logout(self) -> None:
        self.assertIsNone(self.auth.login("auditor@genesisai.local", "wrong-password"))
        res = self.auth.login("auditor@genesisai.local", "Auditor@1234")
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["user"]["role"], "AUDITOR")
        self.assertNotIn("password_hash", res["user"])

        authed = self.auth.authenticate(res["token"])
        self.assertIsNotNone(authed)
        assert authed is not None
        self.assertEqual(authed["email"], "auditor@genesisai.local")

        self.auth.logout(res["token"])
        self.assertIsNone(self.auth.authenticate(res["token"]))

    def test_client_organisation_isolation(self) -> None:
        acme_login = self.auth.login("client.acme@acme.local", "Client@1234")
        globex_login = self.auth.login("client.globex@globex.local", "Client@1234")
        auditor_login = self.auth.login("auditor@genesisai.local", "Auditor@1234")
        assert acme_login and globex_login and auditor_login

        acme_engs = self.db.list_engagements_for_user(acme_login["user"])
        globex_engs = self.db.list_engagements_for_user(globex_login["user"])
        auditor_engs = self.db.list_engagements_for_user(auditor_login["user"])

        self.assertEqual(len(acme_engs), 1)
        self.assertEqual(len(globex_engs), 1)
        self.assertEqual(len(auditor_engs), 2)
        self.assertNotEqual(acme_engs[0]["id"], globex_engs[0]["id"])

        # Acme client CANNOT access Globex engagement and vice versa
        self.assertTrue(self.auth.can_access_engagement(acme_login["user"], acme_engs[0]["id"]))
        self.assertFalse(self.auth.can_access_engagement(acme_login["user"], globex_engs[0]["id"]))
        self.assertFalse(self.auth.can_access_engagement(globex_login["user"], acme_engs[0]["id"]))

    def test_internal_clarifications_hidden_from_client(self) -> None:
        auditor = self.auth.login("auditor@genesisai.local", "Auditor@1234")["user"]
        acme_client = self.auth.login("client.acme@acme.local", "Client@1234")["user"]
        eng_id = self.db.list_engagements_for_user(acme_client)[0]["id"]

        self.db.add_clarification(
            engagement_id=eng_id, request_id=None, author_id=auditor["id"],
            author_name=auditor["full_name"], author_role="AUDITOR",
            message="Please upload Q3 bank statement.", is_internal=False,
        )
        self.db.add_clarification(
            engagement_id=eng_id, request_id=None, author_id=auditor["id"],
            author_name=auditor["full_name"], author_role="AUDITOR",
            message="INTERNAL: Possible cut-off manipulation risk.", is_internal=True,
        )

        client_msgs = self.db.list_clarifications(eng_id, include_internal=False)
        auditor_msgs = self.db.list_clarifications(eng_id, include_internal=True)
        self.assertEqual(len(client_msgs), 1)
        self.assertEqual(len(auditor_msgs), 2)
        self.assertNotIn("INTERNAL", client_msgs[0]["message"])


if __name__ == "__main__":
    unittest.main()
