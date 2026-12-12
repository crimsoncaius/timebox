"""Exercise a separate assistant issuer against disposable Supabase identities."""

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import socket
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.shared.auth import OAuthClientMetadata
from probe import CALLBACK, bearer, query, run
from server import OwnerTokenVerifier


def authorize(browser, metadata, client, session, resource, write=False):
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": client,
        "redirect_uri": CALLBACK,
        "response_type": "code",
        "state": state,
        "scope": "timebox timebox.write",
        "resource": resource,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    endpoint = metadata["authorization_endpoint"]
    denied = browser.get(
        endpoint, params={**params, "resource": "https://other.example/mcp"}
    )
    assert query(denied.headers["location"], "error") == "invalid_target"
    location = consent(
        browser,
        metadata,
        browser.build_request("GET", endpoint, params=params).url,
        session,
        write,
    )
    assert query(location, "state") == state
    data = {
        "client_id": client,
        "grant_type": "authorization_code",
        "redirect_uri": CALLBACK,
        "code": query(location, "code"),
        "code_verifier": verifier,
        "resource": resource,
    }
    token = metadata["token_endpoint"]
    assert (
        browser.post(
            token, data={**data, "code_verifier": secrets.token_urlsafe(48)}
        ).json()["error"]
        == "invalid_grant"
    )
    return browser.post(token, data=data).raise_for_status().json()


def consent(browser, metadata, url, session, write=False):
    browser.cookies.clear()
    response = browser.get(url)
    for _ in range(8):
        assert response.is_redirect, response.status_code
        location = urljoin(str(response.url), response.headers["location"])
        if location.startswith(CALLBACK + "?"):
            return location
        assert location.startswith(metadata["issuer"] + "/")
        if location.startswith(metadata["issuer"] + "/approve/"):
            response = browser.post(
                location,
                headers={**bearer(session), "X-Proof-Write": "yes" if write else "no"},
            )
        else:
            response = browser.get(location)
    raise RuntimeError("Consent did not finish")


def exercise(auth, browser, issuer, secret, listener, resource):
    metadata = (
        browser.get(issuer + "/.well-known/oauth-authorization-server")
        .raise_for_status()
        .json()
    )
    assert metadata["issuer"] == issuer
    assert "timebox" in metadata["scopes_supported"], metadata["scopes_supported"]
    client, other_client = [
        browser.post(
            metadata["registration_endpoint"],
            json={
                "redirect_uris": [CALLBACK],
                "application_type": "native",
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
        )
        .raise_for_status()
        .json()["client_id"]
        for _ in range(2)
    ]
    assert client != other_client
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
    owners = [session["user"]["id"] for session in sessions]
    assert owners[0] != owners[1]

    def make_verifier(owner, audience=resource):
        with patch.dict(
            os.environ,
            TIMEBOX_OAUTH_CLIENT_ID="verifier",
            TIMEBOX_OAUTH_CLIENT_SECRET=secret,
            TIMEBOX_OAUTH_OWNER_SUB=owner,
            TIMEBOX_OAUTH_INTROSPECTION_URL="https://localhost/introspect",
        ):
            verifier = OwnerTokenVerifier(issuer, audience)
        verifier.endpoint = metadata["introspection_endpoint"]
        return verifier

    def verify(tokens, owner, audience=resource):
        verifier = make_verifier(owner, audience)
        return asyncio.run(verifier.verify_token(tokens["access_token"]))

    read = authorize(browser, metadata, client, sessions[0], resource)
    write = authorize(browser, metadata, client, sessions[1], resource, write=True)
    for tokens, owner, expected in [
        (read, owners[0], {"timebox"}),
        (write, owners[1], {"timebox", "timebox.write"}),
    ]:
        result = verify(tokens, owner)
        print("Scopes:", tokens.get("scope"), "verified:", result and result.scopes)
        assert result and result.client_id == client and set(result.scopes) == expected
    assert verify(read, owners[1]) is None
    assert verify(read, owners[0], "https://other.example/mcp") is None
    assert verify(sessions[0], owners[0]) is None
    print(
        "Verified live introspection, subjects, audiences, read default and write opt-in."
    )

    other = authorize(browser, metadata, other_client, sessions[0], resource)

    def refresh(tokens, resource=resource, client_id=client):
        return browser.post(
            metadata["token_endpoint"],
            data={
                "client_id": client_id,
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
                "resource": resource,
            },
        )

    assert (
        refresh(read, resource="https://other.example/mcp").json()["error"]
        == "invalid_target"
    )
    renewed = refresh(read).raise_for_status().json()
    assert verify(renewed, owners[0]).scopes == ["timebox"]

    def revoke():
        browser.post(
            metadata["revocation_endpoint"],
            data={"client_id": client, "token": renewed["refresh_token"]},
        ).raise_for_status()

    verifiers = [make_verifier(owner) for owner in owners]
    asyncio.run(
        exercise_mcp(
            listener,
            resource,
            metadata,
            verifiers,
            browser,
            sessions[0],
            renewed,
            write,
            other,
            revoke,
        )
    )
    assert verify(read, owners[0]) is None and verify(renewed, owners[0]) is None
    assert refresh(renewed).json()["error"] == "invalid_grant"
    assert verify(other, owners[0]).client_id == other_client
    assert verify(
        refresh(other, client_id=other_client).raise_for_status().json(), owners[0]
    ).scopes == ["timebox"]
    assert verify(write, owners[1]) and verify(
        refresh(write).raise_for_status().json(), owners[1]
    )
    print(
        "Revocation invalidated both access tokens and refresh; other client and account unaffected."
    )


class InvitedUsers:
    def __init__(self, verifiers):
        self.verifiers = verifiers

    async def verify_token(self, token):
        for verifier in self.verifiers:
            if result := await verifier.verify_token(token):
                return result
        return None


class MemoryStorage:
    tokens = client = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, client):
        self.client = client


@asynccontextmanager
async def connect(resource, **options):
    async with (
        httpx.AsyncClient(trust_env=False, **options) as http,
        streamable_http_client(resource, http_client=http) as (incoming, outgoing, _),
        ClientSession(incoming, outgoing) as session,
    ):
        await session.initialize()
        yield session


async def exercise_mcp(
    listener,
    resource,
    metadata,
    verifiers,
    browser,
    login,
    renewed,
    write,
    other,
    revoke,
):
    app = FastMCP(
        "Synthetic Timebox",
        stateless_http=True,
        json_response=True,
        auth=AuthSettings(
            issuer_url=metadata["issuer"],
            resource_server_url=resource,
            required_scopes=["timebox"],
            validate_token_resource=True,
        ),
        token_verifier=InvitedUsers(verifiers),
    )
    values = {verifier.owner: secrets.token_hex(8) for verifier in verifiers}
    first, second = values.values()

    @app.tool()
    def read_value() -> str:
        return values[get_access_token().subject]

    @app.tool()
    def write_value(value: str) -> str:
        token = get_access_token()
        if "timebox.write" not in token.scopes:
            raise PermissionError("timebox.write required")
        values[token.subject] = value
        return value

    async def redirect(url):
        nonlocal callback
        assert url.startswith(metadata["authorization_endpoint"] + "?")
        callback = consent(browser, metadata, url, login)

    async def receive():
        return query(callback, "code"), query(callback, "state")

    callback = None
    storage = MemoryStorage()
    oauth = OAuthClientProvider(
        resource,
        OAuthClientMetadata(
            redirect_uris=[CALLBACK],
            token_endpoint_auth_method="none",
        ),
        storage,
        redirect,
        receive,
    )

    async def expect(session, expected):
        result = await session.call_tool("read_value", {})
        assert not result.isError and result.content[0].text == expected

    server = uvicorn.Server(
        uvicorn.Config(app.streamable_http_app(), log_level="warning")
    )
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("MCP server did not start")
            await asyncio.sleep(0.01)
        async with connect(resource, auth=oauth) as sdk:
            assert storage.client and storage.tokens.scope == "timebox"
            assert {tool.name for tool in (await sdk.list_tools()).tools} == {
                "read_value",
                "write_value",
            }
            await expect(sdk, first)
            print(
                "SDK discovery, registration, PKCE, consent and authenticated read passed."
            )
        async with connect(resource, headers=bearer(write)) as writer:
            await expect(writer, second)
            revoked = False
            try:
                async with connect(resource, headers=bearer(renewed)) as reader:
                    await expect(reader, first)
                    denied = await reader.call_tool("write_value", {"value": "blocked"})
                    assert (
                        denied.isError
                        and "timebox.write required" in denied.content[0].text
                    )
                    await expect(reader, first)
                    assert not (
                        await writer.call_tool("write_value", {"value": "updated"})
                    ).isError
                    await expect(writer, "updated")
                    await expect(reader, first)
                    revoke()
                    revoked = True
                    await reader.call_tool("read_value", {})
                    raise AssertionError("Revoked reader could still call a tool")
            except* httpx.HTTPStatusError as errors:
                assert revoked and not errors.subgroup(
                    lambda error: (
                        isinstance(error, httpx.HTTPStatusError)
                        and error.response.status_code != 401
                    )
                )
            await expect(writer, "updated")
            async with connect(resource, headers=bearer(other)) as alternate:
                await expect(alternate, first)
            print(
                "Scoped tools, subject isolation, revoked HTTP 401 and unaffected grants passed."
            )
    finally:
        server.should_exit = True
        await task


def check(auth, _hook):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        start_issuer(auth, listener)


def start_issuer(auth, listener):
    resource = f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"
    with subprocess.Popen(
        ["node", "issuer.mjs"],
        cwd=Path(__file__).parent / "assistant",
        env={
            "PATH": os.environ["PATH"],
            "PROOF_AUTH": str(auth.base_url).rstrip("/"),
            "PROOF_RESOURCE": resource,
        },
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            with httpx.Client(trust_env=False) as browser:
                exercise(
                    auth,
                    browser,
                    listener=listener,
                    resource=resource,
                    **json.loads(process.stdout.readline()),
                )
        finally:
            process.terminate()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    run(False, check)
