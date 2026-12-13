"""Account OAuth for the HTTP resource server and the local stdio client."""

import asyncio
import base64
import hashlib
import os
import secrets
import time
import webbrowser
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from mcp.server.auth.provider import AccessToken


def secure_url(value):
    url = urlsplit(value)
    local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        (url.scheme != "https" and not local)
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or "\\" in value
    ):
        raise ValueError(
            "Timebox requires HTTPS or HTTP loopback URLs without credentials, query or fragment."
        )
    return value.rstrip("/")


class AccountVerifier:
    def __init__(self, issuer, resource, *, transport=None):
        self.issuer = secure_url(issuer)
        self.resource = secure_url(resource)
        self.transport = transport
        if urlsplit(self.issuer).path or urlsplit(self.resource).path != "/mcp":
            raise ValueError(
                "Use the API origin as issuer and a resource URL ending in /mcp at the domain root."
            )

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token.startswith("tba_"):
            return None
        try:
            async with httpx.AsyncClient(timeout=10, transport=self.transport) as client:
                response = await client.post(
                    self.issuer + "/oauth/mcp/exchange", headers={"Authorization": f"Bearer {token}"}
                )
                response.raise_for_status()
                claims = response.json()
            if (
                not isinstance(claims, dict)
                or claims.get("iss") != self.issuer
                or claims.get("aud") != self.resource
            ):
                return None
            if not all(
                isinstance(claims.get(key), str) and claims[key]
                for key in ("token", "scope", "client_id", "sub")
            ):
                return None
            if (
                type(claims.get("exp")) is not int
                or claims["exp"] <= time.time()
                or not claims["token"].startswith("tbm_")
            ):
                return None
            return AccessToken(
                token=claims["token"],
                client_id=claims["client_id"],
                subject=claims["sub"],
                scopes=claims["scope"].split(),
                expires_at=claims["exp"],
                resource=self.resource,
            )
        except (httpx.HTTPError, ValueError):
            return None


class LocalAuthorization:
    def __init__(self, verifier):
        self.verifier = verifier
        self.lock = asyncio.Lock()
        self.grant = None
        self.refresh = None

    async def access(self):
        async with self.lock:
            if self.grant and self.grant.expires_at > time.time() + 10:
                return self.grant
            async with httpx.AsyncClient(base_url=self.verifier.issuer, timeout=15) as client:
                data = self.refresh or await self.authorize(client)
                response = await client.post(
                    "/oauth/token", data={**data, "resource": self.verifier.resource}
                )
                if not response.is_success:
                    self.refresh = None
                    raise ValueError("Timebox authorization expired or was revoked. Connect again.")
                tokens = response.json()
                self.grant = await self.verifier.verify_token(tokens["access_token"])
                if not self.grant:
                    raise ValueError("Timebox rejected this MCP grant.")
                self.refresh = {
                    "client_id": data["client_id"],
                    "grant_type": "refresh_token",
                    "refresh_token": tokens["refresh_token"],
                }
                return self.grant

    async def authorize(self, client):
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        result = asyncio.get_running_loop().create_future()

        async def callback(reader, writer):
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=5)
                method, target, _ = line.decode("ascii").split()
                url = urlsplit(target)
                query = parse_qs(url.query)
                if (
                    method != "GET"
                    or url.path != "/callback"
                    or query.get("state") != [state]
                    or result.done()
                ):
                    writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                else:
                    result.set_result(query.get("code", [None])[0])
                    writer.write(
                        b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\n"
                        b"Connection: close\r\n\r\nReturn to your Timebox client. You may close this tab."
                    )
                await writer.drain()
            except (ValueError, TimeoutError, OSError):
                pass
            finally:
                writer.close()

        async with await asyncio.start_server(callback, "127.0.0.1", 0) as listener:
            redirect = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}/callback"
            scope = "timebox timebox.write" if os.getenv("TIMEBOX_MCP_REQUEST_WRITE") == "1" else "timebox"
            registration = await client.post(
                "/oauth/register",
                json={
                    "client_name": os.getenv("TIMEBOX_MCP_CLIENT_NAME", "Timebox local plugin"),
                    "redirect_uris": [redirect],
                    "token_endpoint_auth_method": "none",
                    "scope": scope,
                },
            )
            registration.raise_for_status()
            client_id = registration.json()["client_id"]
            query = urlencode(
                {
                    "client_id": client_id,
                    "redirect_uri": redirect,
                    "scope": scope,
                    "state": state,
                    "response_type": "code",
                    "code_challenge_method": "S256",
                    "code_challenge": challenge,
                    "resource": self.verifier.resource,
                }
            )
            if not await asyncio.to_thread(
                webbrowser.open, self.verifier.issuer + "/oauth/authorize?" + query
            ):
                raise ValueError("Could not open your browser to authorize Timebox.")
            try:
                code = await asyncio.wait_for(result, timeout=300)
            except TimeoutError:
                raise ValueError("Timebox approval timed out.") from None
            if not code:
                raise ValueError("Timebox access was not approved.")
            return {
                "client_id": client_id,
                "grant_type": "authorization_code",
                "redirect_uri": redirect,
                "code": code,
                "code_verifier": verifier,
            }
