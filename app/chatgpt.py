"""Sign in with ChatGPT for local apps. Never log the callback or token responses."""

import base64
import hashlib
import json
import secrets
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PySide6.QtCore import QLockFile

from network_io import read_json

try:
    from pywintypes import error as ProtectionError
except ImportError:
    ProtectionError = OSError

STORAGE_ERRORS = (
    OSError,
    ProtectionError,
    ImportError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RecursionError,
)

AUTH = "https://auth.openai.com"
API = "https://api.openai.com/v1"
PLAN = "chatgpt.tokens.use.direct"
DYNAMIC = "dynamic_agent_client"
PRESETS = json.loads(Path(__file__).with_name("recommendation_models.json").read_text(encoding="utf-8-sig"))


def available_presets(catalog):
    listed = {row["slug"]: row for row in catalog if row.get("slug") and row.get("visibility") == "list"}
    options = {}
    for slug, preset in PRESETS.items():
        if slug in listed:
            options[slug] = dict(model=slug)
            if preset.get("effort"):
                options[slug]["reasoning"] = dict(effort=preset["effort"])
        elif preset.get("base") in listed:
            base = listed[preset["base"]]
            levels = base.get("supported_reasoning_levels") or []
            if any(level.get("effort") == preset["mode"] for level in levels):
                options[slug] = dict(model=preset["base"], reasoning=dict(effort=preset["mode"]))
            elif preset["mode"] in base.get("display_name", "").lower().split():
                options[slug] = dict(model=preset["base"])
    return options


class Failure(Exception):
    """Only application-owned error keys may be shown in the UI."""


class ProtectedFile:
    """Atomic Windows user-bound storage for both credentials and personal preferences."""

    def __init__(self, directory, name):
        self.path = Path(directory) / (name + ".dpapi")

    def read(self):
        if not self.path.exists():
            return {}
        import win32crypt

        return json.loads(win32crypt.CryptUnprotectData(self.path.read_bytes(), None, None, None, 1)[1])

    def save(self, data):
        import win32crypt

        sealed = win32crypt.CryptProtectData(json.dumps(data).encode(), None, None, None, None, 1)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.path.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(sealed)
        try:
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, *, form=None, body=None, access=None):
    headers = {"User-Agent": "BetterMPV"}
    data = None
    if access:
        headers["Authorization"] = "Bearer " + access
    if form:
        data = urlencode(form).encode()
    if body:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "text/event-stream"
    try:
        return build_opener(NoRedirect).open(Request(url, data, headers), timeout=90 if body else 15)
    except HTTPError as exc:
        with exc:
            if exc.code == 429:
                raise Failure("limit") from None
            if exc.code in (401, 403) or (form and exc.code == 400):
                raise Failure("auth") from None
            raise Failure("service", exc.code) from None


def authorize(host_id, client, cancel):
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # The URL contains a one-time credential.

        def do_GET(self):
            path = urlsplit(self.path)
            params = parse_qs(path.query)
            if path.path != "/auth/callback" or params.get("state") != [state]:
                self.send_error(400)
                return
            if any(len(values) != 1 for values in params.values()):
                self.send_error(400)
                return
            result.update({field_name: values[0] for field_name, values in params.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Return to BetterMPV to check your sign-in. You can close this tab.")

    class Listener(HTTPServer):
        allow_reuse_address = False

        def get_request(self):
            sock, address = super().get_request()
            sock.settimeout(2)
            return sock, address

        def handle_error(self, *args):
            pass

    with Listener(("127.0.0.1", 0), Callback) as server:
        server.timeout = 0.3
        redirect = f"http://127.0.0.1:{server.server_port}/auth/callback"
        query = dict(
            client_id=client or DYNAMIC,
            ext_agent_host_id=host_id,
            response_type="code",
            redirect_uri=redirect,
            resource=API,
            scope="openid profile email offline_access resource.invoke " + PLAN,
            state=state,
            nonce=nonce,
            code_challenge_method="S256",
            code_challenge=challenge,
        )
        if not client:
            query["agent_name_hint"] = "BetterMPV"
        if not webbrowser.open(AUTH + "/api/accounts/authorize?" + urlencode(query)):
            raise Failure("browser")
        deadline = time.monotonic() + 300
        while not result:
            if cancel.is_set():
                raise Failure("cancel")
            if time.monotonic() > deadline:
                raise Failure("timeout")
            server.handle_request()
    issued = result.get("client_id", client)
    if (
        "error" in result
        or not result.get("code")
        or not issued
        or issued == DYNAMIC
        or (client and client != issued)
    ):
        raise Failure("auth")
    return dict(
        client_id=issued,
        code=result["code"],
        redirect_uri=redirect,
        code_verifier=verifier,
        grant_type="authorization_code",
    ), nonce


def identity(token, client, nonce, subject):
    import jwt

    try:
        key = jwt.PyJWKClient(AUTH + "/.well-known/jwks.json", timeout=12).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            issuer=AUTH,
            audience=client,
            options={"require": ["exp", "sub", "nonce"]},
        )
    except jwt.PyJWTError:
        raise Failure("auth") from None
    if claims["nonce"] != nonce or not claims["sub"] or (subject and claims["sub"] != subject):
        raise Failure("auth")
    return dict(subject=claims["sub"], email=claims.get("email", ""), client_id=client)


def _response_object(response):
    try:
        data = read_json(response)
    except (ValueError, RecursionError):
        raise Failure("service") from None
    if not isinstance(data, dict):
        raise Failure("service")
    return data


def exchange(form, previous=None):
    with request(AUTH + "/api/accounts/oauth/token", form=dict(form, resource=API)) as response:
        tokens = _response_object(response)
    previous = previous or {}
    scopes = tokens.get("scope", previous.get("scope", ""))
    if PLAN not in scopes.split() or not tokens.get("access_token"):
        raise Failure("auth")
    return dict(
        access=tokens["access_token"],
        refresh=tokens.get("refresh_token") or previous.get("refresh"),
        expires=time.time() + int(tokens["expires_in"]),
        scope=scopes,
        id_token=tokens.get("id_token") or previous.get("id_token"),
    )


def stream_text(response):
    pieces = []
    size = 0
    # HTTPResponse iteration can allocate an entire unbounded event line.
    lines = (
        iter(lambda: response.readline(4_000_001 - size), b"") if hasattr(response, "readline") else response
    )
    for line in lines:
        size += len(line)
        if size > 4_000_000:
            break
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            break
        event = json.loads(data)
        kind = event.get("type")
        if kind == "response.output_text.delta":
            pieces.append(event["delta"])
        elif kind == "response.completed":
            return "".join(pieces)
        elif kind in ("response.failed", "response.incomplete", "error"):
            code = (event.get("response", {}).get("error") or event).get("code", "")
            if "limit" in str(code) or "quota" in str(code):
                raise Failure("limit")
            if code == "subscription_sharing_usage_unavailable":
                raise Failure("auth")
            break
    raise Failure("incomplete")


class Plan:
    def __init__(self, directory):
        self.store = ProtectedFile(directory, "chatgpt")

    def run(self, action, cancel, payload=None):
        # Multiple windows can share a profile. Never race a rotating refresh token.
        lock = QLockFile(str(self.store.path) + ".lock")
        lock.setStaleLockTime(0)  # Interactive consent may outlast the default timeout.
        if not lock.tryLock(500):
            raise Failure("busy")
        try:
            return self._run(action, cancel, payload)
        finally:
            lock.unlock()

    def _run(self, action, cancel, payload):
        account = self.store.read()
        if action == "login":
            import jwt

            if not jwt.algorithms.has_crypto:
                raise ImportError
            if "host" not in account:
                account["host"] = uuid.uuid4().urn
                self.store.save(account)
            registrations = account.get("registrations", [])
            selected = account if account.get("tokens") else {}
            if not selected and isinstance(payload, int) and 0 <= payload < len(registrations):
                selected = registrations[payload]
            form, nonce = authorize(account["host"], selected.get("client_id"), cancel)
            tokens = exchange(form)
            info = identity(tokens["id_token"], form["client_id"], nonce, selected.get("subject"))
            if cancel.is_set():
                raise Failure("cancel")
            others = [
                registration
                for registration in registrations
                if registration["client_id"] != info["client_id"]
            ]
            self.store.save(dict(account, **info, tokens=tokens, registrations=[info, *others]))
            return {"welcome": len(others) == len(registrations)}

        tokens = account.get("tokens")
        if action == "logout":
            account.pop("tokens", None)
            self.store.save(account)
            if tokens and tokens.get("refresh"):
                for delay in (0, 1):
                    time.sleep(delay)
                    try:
                        with request(
                            AUTH + "/api/accounts/oauth/revoke",
                            form=dict(
                                token=tokens["refresh"],
                                token_type_hint="refresh_token",
                                client_id=account["client_id"],
                            ),
                        ) as reply:
                            if reply.status == 200:
                                return {}
                    except (Failure, OSError):
                        pass
                raise Failure("revoke")
            return {}
        if action not in ("ask", "models") or not tokens or PLAN not in tokens["scope"].split():
            raise Failure("auth")
        if tokens["expires"] < time.time() + 90:
            if not tokens["refresh"]:
                raise Failure("auth")
            tokens = exchange(
                dict(
                    grant_type="refresh_token",
                    client_id=account["client_id"],
                    refresh_token=tokens["refresh"],
                ),
                tokens,
            )
            self.store.save(dict(account, tokens=tokens))

        with request(API + "/models", access=tokens["access"]) as reply:
            models = available_presets(_response_object(reply)["models"])
        if action == "models":
            return {"models": list(models), "client": account["client_id"]}
        model = payload.get("model")
        if model not in models:
            raise Failure("unavailable")
        body = dict(payload, store=False, stream=True)
        body.update(models[model])
        with request(API + "/responses", access=tokens["access"], body=body) as reply:
            return stream_text(reply)
