"""Read behulusport.com's /tg/api with a player session (the browser web-login cookie)."""
from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

log = logging.getLogger(__name__)

USER_AGENT = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36")


class AuthError(Exception):
    """No usable player session: settings missing, or the site refused the login or cookie."""


class SiteError(Exception):
    """The site answered with an error status or with something that is not JSON."""


class Site:
    def __init__(self, base: str, phone: str = "", password: str = "", cookie: str = "", timeout: float = 20.0):
        self.base = base.rstrip("/")
        self._phone = phone
        self._password = password
        self._cookie = cookie
        self._timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self._login_lock = threading.Lock()
        self._session_gen = 0  # goes up on every successful login
        self._refused = ""  # why the site refused the login; it is never sent again after that

    @property
    def can_auth(self) -> bool:
        return bool(self._cookie or (self._phone and self._password))

    def _send(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> tuple[int, bytes]:
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Referer": self.base + "/"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Origin"] = self.base
        if self._cookie:
            headers["Cookie"] = self._cookie
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, (exc.read() if exc.fp else b"")
            finally:
                if exc.fp:
                    exc.close()

    def login(self, seen_gen: int | None = None) -> None:
        """Web login with phone + password. Skipped when another thread already logged in after `seen_gen`."""
        if self._cookie:
            raise AuthError("the site refused BEHULU_COOKIE (401): copy a fresh cookie, or use BEHULU_PHONE and BEHULU_PASSWORD")
        if not (self._phone and self._password):
            raise AuthError("no session settings: put BEHULU_PHONE and BEHULU_PASSWORD (or BEHULU_COOKIE) in .env")
        with self._login_lock:
            if seen_gen is not None and seen_gen != self._session_gen:
                return
            if self._refused:  # repeating a wrong password could lock the account
                raise AuthError(self._refused)
            status, raw = self._send("POST", "/tg/api/web-login",
                                     body={"initData": "", "phone": self._phone, "password": self._password})
            if status in (400, 401, 403, 404, 422):
                self._refused = f"web login refused: HTTP {status} {_short(raw)}"
                raise AuthError(self._refused)
            if status != 200:
                raise SiteError(f"web login: HTTP {status} {_short(raw)}")
            self._session_gen += 1
            log.info("logged in to %s", self.base)

    def get_json(self, path: str, params: dict | None = None, auth: bool = True):
        """GET a JSON endpoint. With auth, sends initData= (empty, as the site does in a browser) and logs in on 401."""
        query = dict(params or {})
        if auth:
            query.setdefault("initData", "")
        gen = self._session_gen
        status, raw = self._send("GET", path, query)
        if status == 401 and auth:
            self.login(seen_gen=gen)
            status, raw = self._send("GET", path, query)
            if status == 401:
                raise AuthError(f"GET {path}: still 401 after logging in")
        if status != 200:
            raise SiteError(f"GET {path}: HTTP {status} {_short(raw)}")
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise SiteError(f"GET {path}: answer is not JSON") from exc


def _short(raw: bytes) -> str:
    return raw[:160].decode("utf-8", "replace").replace("\n", " ")
