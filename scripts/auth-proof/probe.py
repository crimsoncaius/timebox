# /// script
# dependencies = ["httpx==0.28.1", "pyjwt[crypto]==2.10.1"]
# ///
"""Run the assistant OAuth contract against disposable Supabase Auth, never a configured service."""

import base64
import hashlib
import json
import os
import secrets
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

CALLBACK = "http://127.0.0.1:3001/callback"
RESOURCE = "https://timebox.example/mcp"


def query(url, key):
    return parse_qs(urlsplit(url).query)[key][0]


def bearer(session):
    return {"Authorization": "Bearer " + session["access_token"]}


def signing_keys():
    private = ec.generate_private_key(ec.SECP256R1())
    key = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private))
    key.update(kid=secrets.token_hex(12), alg="ES256", key_ops=["sign", "verify"])
    return json.dumps([key])


def grant(auth, client_id, session, resource):
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    state = secrets.token_urlsafe(24)
    response = auth.get(
        "/oauth/authorize",
        params={
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "response_type": "code",
            "state": state,
            "scope": "openid offline_access",
            "resource": resource,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
    )
    assert response.is_redirect, response.status_code
    authorization = query(response.headers["location"], "authorization_id")
    path = f"/oauth/authorizations/{authorization}"
    auth.get(path, headers=bearer(session)).raise_for_status()
    consent = auth.post(
        path + "/consent", headers=bearer(session), json={"action": "approve"}
    )
    redirect = consent.raise_for_status().json()["redirect_url"]
    assert redirect.split("?")[0] == CALLBACK and query(redirect, "state") == state
    data = {
        "client_id": client_id,
        "grant_type": "authorization_code",
        "redirect_uri": CALLBACK,
        "code": query(redirect, "code"),
        "code_verifier": verifier,
        "resource": resource,
    }
    tokens = auth.post("/oauth/token", data=data).raise_for_status().json()
    assert auth.post("/oauth/token", data=data).status_code == 400
    return tokens


def probe(auth, hook):
    discovery = (
        auth.get("/.well-known/oauth-authorization-server").raise_for_status().json()
    )
    keys = auth.get("/.well-known/jwks.json").raise_for_status().json()["keys"]
    public = jwt.PyJWK.from_dict(keys[0]).key

    def claims(session):
        return jwt.decode(
            session["access_token"],
            public,
            algorithms=["ES256"],
            issuer="http://localhost:9999",
            audience=["authenticated", RESOURCE],
        )

    assert discovery["issuer"] == "http://localhost:9999"
    blockers = []
    if "timebox" not in discovery["scopes_supported"]:
        blockers.append("Discovery does not advertise the timebox scope.")
    if not discovery.get("introspection_endpoint"):
        blockers.append("Discovery does not advertise introspection.")
    client = (
        auth.post(
            "/oauth/clients/register",
            json={
                "client_name": "Timebox proof",
                "redirect_uris": [CALLBACK],
                "token_endpoint_auth_method": "none",
                "response_types": ["code"],
                "grant_types": ["authorization_code", "refresh_token"],
            },
        )
        .raise_for_status()
        .json()["client_id"]
    )
    denied = auth.post(
        "/signup",
        json={"email": "uninvited@example.org", "password": secrets.token_urlsafe(24)},
    )
    assert denied.status_code == 403 and "Invitation required" in denied.text, (
        denied.status_code
    )
    sessions = [
        auth.post(
            "/signup",
            json={
                "email": f"{name}@example.org",
                "password": secrets.token_urlsafe(24),
            },
        )
        .raise_for_status()
        .json()
        for name in ("first", "second")
    ]
    assert claims(sessions[0])["sub"] != claims(sessions[1])["sub"]
    grants = []
    resources = (
        [RESOURCE, "https://other.example/mcp"] if hook else [RESOURCE, RESOURCE]
    )
    for session, resource in zip(sessions, resources, strict=True):
        assert "client_id" not in claims(session)
        assert claims(session)["aud"] in ("authenticated", ["authenticated"]), claims(
            session
        )["aud"]
        tokens = grant(auth, client, session, resource)
        identity = claims(tokens)
        print(
            "Requested",
            resource,
            "issued",
            identity["aud"],
            "hook saw resource:",
            identity.get("resource_seen"),
        )
        assert (
            identity["sub"] == claims(session)["sub"]
            and identity["client_id"] == client
        )
        assert (
            auth.get("/oauth/userinfo", headers=bearer(tokens))
            .raise_for_status()
            .json()["sub"]
            == identity["sub"]
        )
        assert identity["session_id"] != claims(session)["session_id"]
        grants.append(tokens)
    auth.delete(
        "/user/oauth/grants", params={"client_id": client}, headers=bearer(sessions[0])
    ).raise_for_status()
    for index, tokens in enumerate(grants):
        refreshed = auth.post(
            "/oauth/token",
            data={
                "client_id": client,
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
            },
        )
        if index == 0:
            print(
                "Revoked refresh:",
                refreshed.status_code,
                refreshed.json().get("error_code"),
            )
            assert (
                refreshed.status_code == 400
                and refreshed.json()["error_code"] == "refresh_token_not_found"
            )
            assert claims(tokens)["exp"] > time.time()
            print("Revoked access token still passes offline validation.")
        else:
            renewed_tokens = refreshed.raise_for_status().json()
            renewed = claims(renewed_tokens)
            print(
                "Refresh issued",
                renewed["aud"],
                "hook saw resource:",
                renewed.get("resource_seen"),
            )
            assert (
                renewed["sub"] == claims(tokens)["sub"]
                and renewed["client_id"] == client
            )
            assert renewed["session_id"] == claims(tokens)["session_id"]
    print(
        "Verified invitation rejection, two local identities, PKCE, code replay rejection and independent grant revocation."
    )
    for tokens, resource in zip(
        [*grants, renewed_tokens], [*resources, resources[1]], strict=True
    ):
        try:
            jwt.decode(
                tokens["access_token"],
                public,
                algorithms=["ES256"],
                issuer=discovery["issuer"],
                audience=RESOURCE,
            )
        except jwt.InvalidAudienceError:
            if resource == RESOURCE:
                blockers.append(
                    f"Offline audience check rejected aud={claims(tokens)['aud']}."
                )
        else:
            if resource != RESOURCE:
                blockers.append(
                    "Constant audience override accepted a different service's grant."
                )
    for message in dict.fromkeys(blockers):
        print("BLOCKED:", message)
    return 2 if blockers else 0


def run(hook, check=probe):
    if not __debug__:
        raise RuntimeError("Run without Python optimization so assertions are active")
    project = "tb-proof-" + secrets.token_hex(5)
    environment = dict(
        os.environ,
        PROOF_PASSWORD=secrets.token_hex(24),
        PROOF_SECRET=secrets.token_hex(32),
        PROOF_KEYS=signing_keys(),
        PROOF_HOOK=str(hook).lower(),
    )

    def compose(*args):
        return subprocess.check_output(
            ["docker", "compose", "-p", project, "-f", "compose.yaml", *args],
            cwd=Path(__file__).parent,
            env=environment,
            text=True,
        ).strip()

    try:
        compose("up", "-d")
        address = compose("port", "auth", "9999")
        assert address.startswith("127.0.0.1:")
        with httpx.Client(base_url="http://" + address, trust_env=False) as auth:
            for _ in range(100):
                try:
                    if auth.get("/health").is_success:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.2)
            else:
                raise RuntimeError("Local Supabase Auth did not start")
            return check(auth, hook)
    finally:
        compose("down", "-v")


if __name__ == "__main__":
    raise SystemExit(max(run(False), run(True)))
