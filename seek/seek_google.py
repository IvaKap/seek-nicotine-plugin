# SPDX-FileCopyrightText: 2026 Seek contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sign in to Google, to read playlists that only their owner can see. Knows nothing about Nicotine+.

Google sends the browser back to an address on this computer with a code in it. The password never comes near
this program, and the code is worth nothing without a secret that never leaves it.
"""

import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import threading
import time

from urllib.parse import parse_qs, urlencode, urlparse

import seek_links

from seek_links import LinkError

SCOPE = "https://www.googleapis.com/auth/youtube.readonly"      # Can look, but not change anything
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3/"
TIMEOUT = 20
NO_YOUTUBE = ("Google did not let Seek see your YouTube account. Sign out, sign in again, and tick the box for YouTube "
              "if there is one")
PAGE = ("<!doctype html><meta charset=utf-8><title>Seek</title><body style='font: 16px system-ui; padding: 3rem'>"
        "<h2>{}</h2><p>You can close this tab and go back to Nicotine+.</p>")


def refusal(error):
    """Why the YouTube API said no, as a LinkError that tells what to do about it. None if it gave no known reason."""

    try:
        answer = json.loads(error.body)["error"]
        message = str(answer.get("message") or "")
        reasons = {item.get("reason") for item in (answer.get("errors") or []) + (answer.get("details") or [])}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None

    if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
        project = re.search(r"project[ =](\d+)", message)
        address = ("https://console.cloud.google.com/apis/api/youtube.googleapis.com/overview?project=" + project[1]
                   if project else "https://console.cloud.google.com/apis/library/youtube.googleapis.com")
        text = f"YouTube Data API v3 is not enabled in your Google project. Click Enable at {address}, wait a few " \
               "minutes, and try again"
    elif reasons & {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}:
        text = NO_YOUTUBE
    elif reasons & {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}:
        text = "your Google project has used up what YouTube allows in a day. Try again tomorrow"
    else:
        return None

    problem = LinkError(text)
    problem.status = error.status
    return problem


class Google:

    def __init__(self, path):
        self.path = path            # Where the permission to come back is kept
        self.access_token = ""      # Good for an hour
        self.expires = 0
        self.attempt = None         # Set this to give up on the browser

    def is_signed_in(self):
        return os.path.exists(self.path)

    # Signing in #

    def sign_in(self, client_id, secret, open_page, wait=300):
        """Takes until somebody has agreed in the browser, so not for the main thread."""

        self.cancel()
        attempt = self.attempt = threading.Event()
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        answer = {}

        class Handler(http.server.BaseHTTPRequestHandler):

            timeout = 5         # Some browsers open a connection and say nothing

            def do_GET(self):

                query = {name: values[0] for name, values in parse_qs(urlparse(self.path).query).items()}

                if not secrets.compare_digest(query.get("state", "").encode(), state.encode()):
                    self.send_error(404)        # Not the answer to our question
                    return

                answer.update(query)
                text = PAGE.format("You are signed in." if "code" in query else "You are not signed in.").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(text)))
                self.end_headers()
                self.wfile.write(text)

            def log_message(self, *_args):
                pass

        with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
            address = f"http://127.0.0.1:{server.server_address[1]}"
            server.timeout = 0.5
            open_page("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": client_id, "redirect_uri": address, "response_type": "code", "scope": SCOPE,
                "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
                "access_type": "offline", "prompt": "consent"}))
            end = time.monotonic() + wait

            while not answer and not attempt.is_set() and time.monotonic() < end:
                server.handle_request()

        if "code" not in answer:
            raise LinkError("you did not give permission" if answer else "nothing came back from the browser")

        tokens = self._ask(client_id, secret, grant_type="authorization_code", code=answer["code"],
                           code_verifier=verifier, redirect_uri=address)

        if SCOPE not in str(tokens.get("scope") or SCOPE).split():
            self.access_token = ""
            raise LinkError(NO_YOUTUBE)

        if not tokens.get("refresh_token"):
            raise LinkError("Google did not allow Seek to come back later")

        self._save(tokens["refresh_token"])

    def cancel(self):
        if self.attempt is not None:
            self.attempt.set()

    def sign_out(self):

        token = self._refresh_token()
        self.access_token = ""

        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass

        if token:
            seek_links._fetch_bytes("https://oauth2.googleapis.com/revoke", data=urlencode({"token": token}).encode(),
                                    timeout=TIMEOUT)

    def _save(self, token):

        os.makedirs(os.path.dirname(self.path), exist_ok=True)

        # Nobody else on this computer may read it
        with open(os.open(self.path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                  encoding="utf-8") as handle:
            json.dump({"refresh_token": token}, handle)

        os.replace(self.path + ".new", self.path)

    def _refresh_token(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                return json.load(handle)["refresh_token"]
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    def _ask(self, client_id, secret, **question):

        data = urlencode({"client_id": client_id, "client_secret": secret, **question}).encode()

        try:
            tokens = seek_links._fetch_json(TOKEN_URL, data=data, timeout=TIMEOUT)
        except LinkError as error:
            if error.status == 401:
                raise LinkError("Google did not accept the client ID and secret in the plugin's settings. Compare "
                                f"them with the steps at {seek_links.KEYS_GUIDE}") from error
            if error.status == 400:
                raise LinkError("Google wants you to sign in again. While your Google project is in testing, "
                                f"that is once a week. How to avoid it: {seek_links.KEYS_GUIDE}") from error
            raise

        self.access_token = str(tokens.get("access_token") or "")
        self.expires = time.monotonic() + (tokens.get("expires_in") or 0) - 60
        return tokens

    # Reading #

    def headers(self, client_id, secret):

        if not self.access_token or time.monotonic() > self.expires:
            token = self._refresh_token()

            if not token:
                raise LinkError("sign in to YouTube first")

            self._ask(client_id, secret, grant_type="refresh_token", refresh_token=token)

        return {"Authorization": f"Bearer {self.access_token}"}

    def playlists(self, client_id, secret):
        """[(id, name)] of the signed in user"""

        headers = self.headers(client_id, secret)
        found = [("LL", "Liked videos")]
        page = ""

        for _number in range(10):
            try:
                data = seek_links._fetch_json(API + "playlists?" + urlencode({
                    "part": "snippet,contentDetails", "mine": "true", "maxResults": 50,
                    **({"pageToken": page} if page else {})}), headers, timeout=TIMEOUT)
            except LinkError as error:
                if error.status == 403:
                    raise refusal(error) or LinkError(
                        "Google said no. Is YouTube Data API v3 enabled in your Google project, and did "
                        "you tick the box for YouTube when you signed in?") from error
                raise

            for playlist in data.get("items") or []:
                count = (playlist.get("contentDetails") or {}).get("itemCount")
                name = str((playlist.get("snippet") or {}).get("title") or "Playlist")
                found.append((str(playlist.get("id")), name if count is None else f"{name} ({count})"))

            page = data.get("nextPageToken")

            if not page:
                break

        return found
