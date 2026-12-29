"""What the server refuses before it works: requests that are too large, sign-ins that keep failing, a session taken by a script, a
page of another address, and an evidence folder outside the allowed ones. Everything goes through the real server."""

import json
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent)]
import signin  # noqa: E402

from audit_agent.platform import auth  # noqa: E402
from audit_agent.platform.auth import FailedSignIns, TooManyAttempts  # noqa: E402
from audit_agent.platform.services import MAX_UPLOAD_BYTES as SERVICE_LIMIT  # noqa: E402
from audit_agent.web import server as web  # noqa: E402
from audit_agent.web.platform_api import MAX_UPLOAD_BYTES  # noqa: E402

ADMIN = ("admin@genesisai.local", "Admin@1234")
AUDITOR = ("auditor@genesisai.local", "Auditor@1234")
MB = 1024 * 1024
PAGE = Path(web.__file__).parent / "static" / "index.html"


class Served(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="genesis-refused-")).resolve()
        self.state = web.WebAppState(workspace_dir=str(self.tmp / "work"), output_dir=str(self.tmp / "out"))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(self.state))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def ask(self, method, path, body=None, session="", **headers):
        link = HTTPConnection("127.0.0.1", self.port, timeout=30)
        self.addCleanup(link.close)
        sent = {"Content-Type": "application/json", **({"Cookie": session} if session else {}), **{k.replace("_", "-"): v for k, v in headers.items()}}
        link.request(method, path, body if isinstance(body, (bytes, type(None))) else json.dumps(body), sent)
        answer = link.getresponse()
        self.answer, self.raw = answer, answer.read()
        return answer.status, json.loads(self.raw) if "json" in answer.getheader("Content-Type", "") else {}

    def sign_in(self, who=AUDITOR, **headers):
        status, said = self.ask("POST", "/api/auth/login", {"email": who[0], "password": who[1]}, **headers)
        return (signin.from_answer(self.answer) if status == 200 else ""), status, said

    def announce(self, length, session="", extra=""):
        """Say how long the body is and send none of it: what is refused must be refused without waiting for it."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as link:
            head = f"POST /api/evidence/upload HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n{extra}"
            head += f"Cookie: {session}\r\n" if session else ""
            link.sendall((head + (f"Content-Length: {length}\r\n" if length is not None else "") + "\r\n").encode())
            started = time.monotonic()
            answer = link.recv(4096).decode()
            while not answer.endswith("}"):
                answer += link.recv(4096).decode()
            return int(answer.split()[1]), answer, time.monotonic() - started


class TooLarge(Served):
    def test_above_45_mb_is_refused_without_being_read(self):
        session = self.sign_in()[0]
        for length in (45 * MB + 1, 10 ** 12, 10 ** 40):
            status, answer, took = self.announce(length, session)
            self.assertEqual(status, 413)
            self.assertLess(took, 2)
            self.assertIn("Connection: close", answer)
            self.assertIn("33 MB", answer)

    def test_before_sign_in_64_kb_is_the_most(self):
        self.assertEqual(self.announce(64 * 1024 + 1)[0], 413)
        self.assertEqual(self.announce(64 * 1024 + 1, "genesis_token=made-up")[0], 413)
        self.assertEqual(self.ask("POST", "/api/evidence/upload", b" " * (64 * 1024))[0], 401)          # allowed in size, still not signed in
        session = self.sign_in()[0]
        self.assertNotEqual(self.ask("POST", "/api/evidence/upload", b" " * (64 * 1024 + 1), session)[0], 413)

    def test_a_whole_large_body_still_gets_a_readable_answer(self):
        status, said = self.ask("POST", "/api/auth/login", b"x" * (3 * MB))
        self.assertEqual((status, said["error"]), (413, "Sign in before sending anything this large."))

    def test_a_length_that_is_none_is_refused(self):
        for length, extra in (("-5", ""), ("ten", ""), ("²", ""), (None, "Transfer-Encoding: chunked\r\n")):
            self.assertEqual(self.announce(length, extra=extra)[0], 411, (length, extra))

    def test_the_largest_file_fits_into_the_largest_request(self):
        said = int(re.search(r"const MAX_UPLOAD_BYTES = (\d+) \* 1024 \* 1024;", PAGE.read_text()).group(1)) * MB
        self.assertEqual({said, SERVICE_LIMIT}, {MAX_UPLOAD_BYTES})
        self.assertLess(MAX_UPLOAD_BYTES * 4 / 3 + 64 * 1024, web.MAX_BODY)


class FailedSignIn(Served):
    def test_after_five_failures_the_right_password_has_to_wait_too(self):
        for _ in range(5):
            self.assertEqual(self.sign_in((AUDITOR[0], "wrong-one"))[1], 401)
        _, status, said = self.sign_in()
        self.assertEqual(status, 429)
        self.assertIn("Try again in", said["error"])
        self.assertTrue(0 < int(self.answer.getheader("Retry-After")) <= 15)
        self.assertNotIn("_retry_after", said)
        self.assertEqual(self.sign_in(ADMIN)[1], 200, "another person on this computer is not held up")

    def test_an_unknown_address_is_answered_the_same_way_and_takes_the_same_work(self):
        with mock.patch.object(auth, "verify_password", wraps=auth.verify_password) as checked:
            unknown = [self.sign_in(("nobody@nowhere.local", "wrong-one"))[1:] for _ in range(6)]
            self.assertEqual(checked.call_count, 5)
            known = [self.sign_in((AUDITOR[0], "wrong-one"))[1:] for _ in range(6)]
        self.assertEqual([s for s, _ in unknown], [401] * 5 + [429])
        self.assertEqual(unknown[:5], known[:5])
        self.assertEqual(known[5][0], 429)
        for password in ("", "0" * 32, "Admin@1234"):
            self.assertFalse(auth.verify_password(password, auth._NOBODY))
        scheme, salt, digest = auth._NOBODY.split("$")
        real = auth.hash_password("something").split("$")
        self.assertEqual([scheme, len(salt), len(digest)], [real[0], len(real[1]), len(real[2])], "the same form, so the same work")


class HowLongToWait(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.failed = FailedSignIns(lambda: self.now)

    def wait(self, email="a@b.c", address="1.1.1.1"):
        try:
            self.failed.start(email, address)
            return 0
        except TooManyAttempts as held:
            return held.seconds

    def test_each_failure_doubles_the_time_up_to_a_quarter_of_an_hour(self):
        self.assertEqual([self.wait() for _ in range(5)], [0] * 5)
        seen = []
        for _ in range(9):
            seen.append(self.wait())
            self.now += seen[-1]
            self.assertEqual(self.wait(), 0)
        self.assertEqual(seen, [15, 30, 60, 120, 240, 480, 900, 900, 900])

    def test_a_try_that_was_held_does_not_make_it_longer_and_an_hour_forgets(self):
        [self.wait() for _ in range(5)]
        self.assertEqual([self.wait() for _ in range(50)], [15] * 50)
        self.now += 3601
        self.assertEqual([self.wait() for _ in range(5)], [0] * 5)

    def test_one_address_with_many_people_and_one_person_from_many_addresses(self):
        self.assertEqual([self.wait(f"p{n}@b.c") for n in range(20)], [0] * 20)
        self.assertGreater(self.wait("p21@b.c"), 0)
        self.assertEqual(self.wait("p21@b.c", "2.2.2.2"), 0)
        self.assertEqual([self.wait("x@b.c", f"3.3.3.{n}") for n in range(20)], [0] * 20)
        self.assertGreater(self.wait("x@b.c", "4.4.4.4"), 0)

    def test_signing_in_starts_that_person_again_but_does_not_wipe_out_failures_with_other_names(self):
        for _ in range(4):
            self.wait()
        self.wait()
        self.failed.succeeded("a@b.c", "1.1.1.1")
        self.assertEqual([self.wait() for _ in range(5)], [0] * 5)
        self.assertEqual([self.wait(f"q{n}@b.c") for n in range(10)], [0] * 10)
        self.assertEqual(self.wait("own@b.c"), 0)
        self.failed.succeeded("own@b.c", "1.1.1.1")                          # 4 + 5 + 10 failures of this computer stay
        self.assertEqual(self.wait("z@b.c"), 0)                              # the 20th
        self.assertGreater(self.wait("y@b.c"), 0)

    def test_many_at_once_gain_nothing(self):
        done = []
        threads = [threading.Thread(target=lambda: done.append(self.wait())) for _ in range(40)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(done.count(0), 5)


class TheSession(Served):
    def test_the_token_is_in_the_cookie_and_nowhere_else(self):
        session, status, said = self.sign_in()
        self.assertEqual((status, set(said)), (200, {"user", "expires_at"}))
        token = session.partition("=")[2]
        self.assertNotIn(token, self.raw.decode())
        cookie = self.answer.getheader("Set-Cookie")
        for part in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie)
        self.assertEqual(self.ask("GET", "/api/auth/me", session=session)[0], 200)
        self.assertEqual(self.ask("GET", "/api/auth/me", Authorization="Bearer " + token)[0], 401)
        self.assertEqual(self.ask("GET", "/api/auth/me", X_Genesis_Token=token)[0], 401)
        self.assertEqual(self.ask("GET", "/api/auth/me?token=" + token)[0], 401)
        self.ask("POST", "/api/auth/logout", {}, session)
        self.assertIn("Max-Age=0", self.answer.getheader("Set-Cookie"))
        self.assertEqual(self.ask("GET", "/api/auth/me", session=session)[0], 401)

    def test_two_copies_on_one_computer_have_different_cookies(self):
        name = self.sign_in()[0].partition("=")[0]
        self.assertEqual(name, f"genesis_token_{self.port}")
        self.assertTrue(self.sign_in(Host="localhost")[0].startswith("genesis_token="))

    def test_a_page_of_another_address_cannot_use_the_session(self):
        session = self.sign_in()[0]
        for origin in ("http://127.0.0.1:1", "https://elsewhere.example", "null"):
            for method, path in (("POST", "/api/auth/logout"), ("PATCH", "/api/engagements/x/assistant/sessions/y"), ("DELETE", "/api/engagements/x/assistant/sessions/y")):
                self.assertEqual(self.ask(method, path, {}, session, Origin=origin)[0], 403, (origin, method))
        self.assertEqual(self.ask("GET", "/api/auth/me", session=session)[0], 200, "still signed in")
        self.assertEqual(self.ask("POST", "/api/auth/logout", {}, session, Origin=f"http://127.0.0.1:{self.port}")[0], 200)

    def test_the_page_holds_no_token_and_runs_only_its_own_scripts(self):
        self.ask("GET", "/")
        page, policy = self.raw.decode(), self.answer.getheader("Content-Security-Policy")
        self.assertEqual(re.findall(r"localStorage\.\w+\('genesis\.token'[^)]*\)", page), ["localStorage.removeItem('genesis.token')"])
        self.assertNotIn("Bearer", page)
        rules = dict(r.strip().split(" ", 1) for r in policy.split(";"))
        self.assertEqual((rules["default-src"], rules["connect-src"], rules["frame-ancestors"], rules["base-uri"]), ("'none'", "'self'", "'none'", "'none'"))
        self.assertEqual(len(rules["script-src"].split()), page.count("<script>"))
        self.assertTrue(all(re.fullmatch(r"'sha256-[A-Za-z0-9+/]{43}='", s) for s in rules["script-src"].split()))
        # the policy would silently switch these off
        self.assertEqual(re.findall(r"<script\s[^>]*>", page), [])
        self.assertEqual(re.findall(r"<[^>]*\son[a-z]+\s*=\s*[\"'][^>]*>", page), [])
        self.assertNotIn("javascript:", page)
        self.assertIsNone(re.search(r"\beval\(|new Function\(", page))


class TheEvidenceFolder(Served):
    def change(self, folder, session):
        return self.ask("POST", "/api/workspace", {"directory": str(folder)}, session)

    def test_only_the_allowed_folders_and_what_is_below_them(self):
        session = self.sign_in(ADMIN)[0]
        inside, beside = self.tmp / "work" / "client a", self.tmp / "workshop"
        for folder in (inside, beside):
            folder.mkdir()
        (self.tmp / "work" / "way out").symlink_to(beside)
        self.assertEqual(self.change(inside, session)[0], 200)
        self.assertEqual(self.state.workspace_dir, inside)
        for folder in ("/", "~", "", "/etc", beside, self.tmp, inside / ".." / ".." / "workshop", self.tmp / "work" / "way out", "/does/not/exist"):
            status, said = self.change(folder, session)
            self.assertEqual(status, 403, folder)
            self.assertIn("GENESIS_WORKSPACE_ROOTS", said["error"])
        self.assertEqual(self.state.workspace_dir, inside)
        self.assertEqual(self.change(self.tmp / "work" / "nothing here", session)[0], 400)
        self.assertEqual(self.change(self.tmp / "work", session)[0], 200, "back to the folder it started with")
        self.assertEqual(self.change(inside, self.sign_in()[0])[0], 403, "an administrator only")

    def test_who_starts_the_server_can_allow_more(self):
        with mock.patch.dict("os.environ", {"GENESIS_WORKSPACE_ROOTS": f"{self.tmp / 'more'}: :{self.tmp / 'other'}"}):
            roots = web.workspace_roots(self.tmp)
        self.assertEqual(roots, (self.tmp, self.tmp / "more", self.tmp / "other"))
        self.assertEqual(web.workspace_roots(self.tmp), (self.tmp,))
