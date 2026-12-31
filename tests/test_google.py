# SPDX-License-Identifier: GPL-3.0-or-later
"""python3 tests/test_google.py (opens a port on this computer, but asks Google nothing)"""
import base64
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest

from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import ProxyHandler, build_opener

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "seek"))

import seek_google
import seek_links
import seek_lists

browser = build_opener(ProxyHandler({})).open


class GoogleTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "data", "youtube.json")
        self.google = seek_google.Google(self.path)
        self.question = {}

    def answer(self, **changes):
        """A browser in which somebody agrees at once"""

        def open_page(url):
            self.question = {name: values[0] for name, values in parse_qs(urlparse(url).query).items()}

            def visit():
                address = self.question["redirect_uri"]
                for wrong in ("/favicon.ico", "/?code=evil&state=guess"):
                    try:
                        browser(address + wrong).close()
                    except HTTPError as error:
                        self.assertEqual(error.code, 404)
                        error.close()
                with browser(address + "/?" + urlencode({"state": self.question["state"], **changes})) as page:
                    self.page = page.read().decode()

            self.browser = threading.Thread(target=visit)
            self.browser.start()
            self.addCleanup(self.browser.join)

        return open_page

    def test_sign_in_and_out(self):
        tokens = {"access_token": "short", "refresh_token": "long", "expires_in": 3600}
        with patch.object(seek_links, "_fetch_json", return_value=tokens) as fetch:
            self.google.sign_in("id", "secret", self.answer(code="right"))
        self.browser.join()
        self.assertIn("You are signed in", self.page)
        sent = parse_qs(fetch.call_args.kwargs["data"].decode())
        self.assertEqual(sent["code"], ["right"])
        challenge = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"][0].encode()).digest())
        self.assertEqual(self.question["code_challenge"], challenge.decode().rstrip("="))
        self.assertNotIn("secret", str(self.question))
        self.assertTrue(self.question["scope"].endswith("youtube.readonly"))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & (0 if os.name == "nt" else 0o77), 0)

        with patch.object(seek_links, "_fetch_json") as fetch:
            self.assertEqual(self.google.headers("id", "secret"), {"Authorization": "Bearer short"})
            fetch.assert_not_called()

        again = seek_google.Google(self.path)       # After a restart
        with patch.object(seek_links, "_fetch_json", return_value={"access_token": "new", "expires_in": 3600}) as fetch:
            self.assertEqual(again.headers("id", "secret"), {"Authorization": "Bearer new"})
        self.assertIn("refresh_token=long", fetch.call_args.kwargs["data"].decode())
        with patch.object(seek_links, "_fetch_bytes") as fetch:
            again.sign_out()
        self.assertEqual(fetch.call_args.kwargs["data"], b"token=long")
        self.assertFalse(again.is_signed_in())
        with self.assertRaisesRegex(seek_links.LinkError, "sign in"):
            again.headers("id", "secret")

    def test_no_permission(self):
        with self.assertRaisesRegex(seek_links.LinkError, "permission"):
            self.google.sign_in("id", "secret", self.answer(error="access_denied"))
        with self.assertRaisesRegex(seek_links.LinkError, "nothing came back"):
            self.google.sign_in("id", "secret", lambda _url: self.google.cancel())
        self.assertFalse(self.google.is_signed_in())

    def test_no_youtube(self):
        """Signed in, but without the permission that was asked for"""
        tokens = {"access_token": "short", "refresh_token": "long", "scope": "openid"}
        with (patch.object(seek_links, "_fetch_json", return_value=tokens),
              self.assertRaisesRegex(seek_links.LinkError, "tick the box")):
            self.google.sign_in("id", "secret", self.answer(code="right"))
        self.browser.join()
        self.assertFalse(self.google.is_signed_in())

    def test_refusals(self):
        """What Google really says goes through the same path as over the network"""
        def says(reason, message=""):
            body = json.dumps({"error": {"code": 403, "message": message, "errors": [{"reason": reason}]}}).encode()
            return patch.object(seek_links, "urlopen", side_effect=lambda *_args, **_options: self.raises(body))

        self.google.access_token, self.google.expires = "short", float("inf")
        liked = "https://www.youtube.com/playlist?list=LL"
        other = "https://www.youtube.com/playlist?list=PL123"
        off = "YouTube Data API v3 has not been used in project 1234 before or it is disabled."

        for ask in (lambda: self.google.playlists("id", "secret"),
                    lambda: seek_lists.read(liked, google_headers=lambda: self.google.headers("id", "secret")),
                    lambda: seek_lists.read(other, youtube_key="k")):
            with says("accessNotConfigured", off), self.assertRaisesRegex(seek_links.LinkError, "project=1234,"):
                ask()
            with says("insufficientPermissions"), self.assertRaisesRegex(seek_links.LinkError, "tick the box"):
                ask()
            with says("quotaExceeded"), self.assertRaisesRegex(seek_links.LinkError, "tomorrow"):
                ask()

        with says("forbidden"), self.assertRaisesRegex(seek_links.LinkError, "did not accept the API key"):
            seek_lists.read(other, youtube_key="k")
        for body in (b"", b"<html>", b"[]", b'{"error": "x"}', b'{"error": {"errors": ["x"]}}'):
            error = seek_links.LinkError("x")
            error.body = body
            self.assertIsNone(seek_google.refusal(error))

    @staticmethod
    def raises(body):
        raise HTTPError("https://x", 403, "Forbidden", {}, io.BytesIO(body))

    def test_playlists(self):
        self.google.access_token, self.google.expires = "short", float("inf")
        pages = [{"items": [{"id": "PL1", "snippet": {"title": "House"}, "contentDetails": {"itemCount": 3}}],
                  "nextPageToken": "x"}, {"items": [{"id": "PL2", "snippet": {"title": "Dub"}}]}]
        with patch.object(seek_links, "_fetch_json", side_effect=pages):
            self.assertEqual(self.google.playlists("id", "secret"),
                             [("LL", "Liked videos"), ("PL1", "House (3)"), ("PL2", "Dub")])
        liked = {"items": [{"snippet": {"title": "A - One", "videoOwnerChannelTitle": "A"}}]}
        with patch.object(seek_links, "_fetch_json", return_value=liked) as fetch:
            found = seek_lists.read("https://www.youtube.com/playlist?list=LL",
                                    google_headers=lambda: self.google.headers("id", "secret"))
        self.assertEqual(found["items"], [("A One", "A - One")])
        self.assertEqual(fetch.call_args.args[1], {"Authorization": "Bearer short"})


if __name__ == "__main__":
    unittest.main()
