"""Single-user, single-worker ChatGPT plan connection. Never serialize credentials to the UI."""
import base64
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

ISSUER = "https://auth.openai.com"
API = "https://api.openai.com/v1"
SCOPE = "chatgpt.tokens.use.direct"
DIRECTORY = Path.home() / ".config" / "timebox" / "chatgpt"
LOCK = threading.RLock()
pending = None
error = None


class PlanError(RuntimeError):
    def __init__(self, message):
        super().__init__(message)
        self.public_message = message


def load():
    try:
        return json.loads((DIRECTORY / "connection.json").read_text())
    except FileNotFoundError:
        return {}


def save(data):
    DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=DIRECTORY, mode="w", delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, DIRECTORY / "connection.json")


def exchange(data, **grant):
    response = httpx.post(ISSUER + "/api/accounts/oauth/token", timeout=15,
                          data=dict(client_id=data["client_id"], resource=API, **grant))
    if response.status_code in (400, 401, 403):
        raise PlanError("Reconnect ChatGPT in Settings to use your plan.")
    response.raise_for_status()
    tokens = response.json()
    scopes = tokens.get("scope", data.get("scope", ""))
    if SCOPE not in scopes.split() or not tokens.get("refresh_token") or not tokens.get("access_token"):
        raise PlanError("Enable ChatGPT plan usage when connecting Timebox.")
    return dict(data, scope=scopes, access_token=tokens["access_token"], refresh_token=tokens["refresh_token"],
                expires=time.time() + tokens["expires_in"], id_token=tokens.get("id_token", data.get("id_token")))


def access_token():
    with LOCK:
        data = load()
        if not data.get("access_token"):
            raise PlanError("Connect ChatGPT in Settings to use Assistant.")
        if data["expires"] < time.time() + 90:
            data = exchange(data, grant_type="refresh_token", refresh_token=data["refresh_token"])
            save(data)
        return data["access_token"]


def catalog(token):
    response = httpx.get(API + "/models", headers={"Authorization": "Bearer " + token}, timeout=12)
    response.raise_for_status()
    models = [{"slug": m["slug"], "name": m["display_name"]} for m in response.json()["models"]
              if m["visibility"] == "list"]
    if not models:
        raise PlanError("No models are available for this ChatGPT account.")
    return models


def complete(params, attempt):
    client = params.get("client_id")
    if "error" in params or not params.get("code") or not client or client == "dynamic_agent_client":
        raise PlanError("ChatGPT sign-in was cancelled or incomplete.")
    data = exchange(dict(host=attempt["host"], client_id=client), grant_type="authorization_code",
                    code=params["code"], redirect_uri=attempt["redirect"], code_verifier=attempt["verifier"])
    keys = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", timeout=10)
    key = keys.get_signing_key_from_jwt(data["id_token"])
    claims = jwt.decode(data["id_token"], key.key, algorithms=["RS256"], audience=client,
                        issuer=ISSUER, options={"require": ["exp", "sub", "nonce"]})
    if claims["nonce"] != attempt["nonce"]:
        raise PlanError("Could not verify ChatGPT sign-in.")
    models = catalog(data["access_token"])
    return dict(data, subject=claims["sub"], email=claims.get("email"), models=models, model=models[0]["slug"])


class Callback(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass  # The callback URL contains a single-use code.

    def do_GET(self):
        global pending, error
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        attempt = self.server.attempt
        if (url.path != "/auth/callback" or query.get("state") != [attempt["state"]]
                or any(len(v) != 1 for v in query.values())):
            self.send_error(400)
            return
        try:
            data = complete({k: v[0] for k, v in query.items()}, attempt)
            with LOCK:
                if pending is not attempt:
                    self.send_error(400)
                    return
                save(data)
                pending = None
            message = "Connected. Return to Timebox."
        except Exception as exc:
            with LOCK:
                if pending is attempt:
                    pending = None
                    error = str(exc) if isinstance(exc, PlanError) else "ChatGPT connection failed. Try again."
            message = "Sign-in failed. Return to Timebox and try again."
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(message.encode())


def listen(server):
    global pending, error
    deadline = time.monotonic() + 300
    with server:
        server.timeout = 1
        while pending is server.attempt and time.monotonic() < deadline:
            server.handle_request()
    with LOCK:
        if pending is server.attempt:
            pending = None
            error = "Sign-in timed out. Try again."


def start():
    global pending, error
    with LOCK:
        data = load()
        if data.get("access_token"):
            raise PlanError("Disconnect the current account first.")
        if not data:
            data = {"host": uuid.uuid4().urn}
            save(data)
        server = HTTPServer(("127.0.0.1", 0), Callback)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        pending = server.attempt = dict(host=data["host"], nonce=secrets.token_urlsafe(), state=secrets.token_urlsafe(),
                                        redirect=f"http://127.0.0.1:{server.server_port}/auth/callback", verifier=verifier)
        error = None
        threading.Thread(target=listen, args=(server,), daemon=True).start()
        return ISSUER + "/api/accounts/authorize?" + urlencode(dict(
            client_id="dynamic_agent_client", agent_name_hint="Timebox", ext_agent_host_id=data["host"],
            response_type="code", redirect_uri=pending["redirect"], resource=API, state=pending["state"],
            nonce=pending["nonce"], code_challenge_method="S256", code_challenge=challenge,
            scope="openid profile email offline_access resource.invoke " + SCOPE))


def disconnect():
    global pending, error
    with LOCK:
        pending = error = None
        data = load()
        if data:
            save({"host": data["host"]})
    if data.get("refresh_token"):
        try:
            httpx.post(ISSUER + "/api/accounts/oauth/revoke", timeout=6, data=dict(
                token=data["refresh_token"], token_type_hint="refresh_token", client_id=data["client_id"])).raise_for_status()
        except httpx.HTTPError:
            raise PlanError("Disconnected locally. Review access in ChatGPT settings.") from None
