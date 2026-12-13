import base64
import datetime as dt
import json
import re
import time
from dataclasses import replace
from uuid import UUID

import httpx

from app.services.accounts import AccessDenied, GoogleIdentity


def authenticate_google(token: str, *, url: str, publishable_key: str) -> GoogleIdentity:
    """Trust the session's OAuth AMR only after GoTrue verifies this exact token."""
    if (
        not isinstance(url, str)
        or not re.fullmatch(r"https://[a-z0-9]{20}\.supabase\.co/?", url)
        or not isinstance(publishable_key, str)
        or not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", publishable_key)
        or not isinstance(token, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token)
    ):
        raise AccessDenied

    issuer = f"{url.removesuffix('/')}/auth/v1"
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode())
        if (
            not isinstance(claims, dict)
            or claims.get("iss") != issuer
            or claims.get("aud") not in ("authenticated", ["authenticated"])
            or claims.get("role") != "authenticated"
            or claims.get("is_anonymous") is not False
            or "client_id" in claims
            or type(claims.get("exp")) is not int
            or claims["exp"] <= time.time()
            or not isinstance(claims.get("sub"), str)
            or not isinstance(claims.get("session_id"), str)
            or not UUID(claims["session_id"]).int
        ):
            raise AccessDenied
        subject = UUID(claims["sub"])
        if not subject.int:
            raise AccessDenied

        response = httpx.get(
            f"{issuer}/user",
            headers={"apikey": publishable_key, "Authorization": f"Bearer {token}"},
            follow_redirects=False,
            trust_env=False,
            timeout=5,
        )
        if response.status_code != 200:
            raise AccessDenied
        user = response.json()
    except (ValueError, RecursionError, httpx.HTTPError) as error:
        raise AccessDenied from error

    if not isinstance(user, dict) or user.get("is_anonymous") is not False:
        raise AccessDenied
    identity = GoogleIdentity.from_authenticated_user(user, subject)
    methods = claims.get("amr", [])
    if not isinstance(methods, list):
        raise AccessDenied
    oauth = [
        entry.get("timestamp")
        for entry in methods
        if isinstance(entry, dict) and entry.get("method") == "oauth"
    ]
    if len(oauth) != 1 or type(oauth[0]) is not int or not 0 < oauth[0] <= time.time():
        raise AccessDenied
    return replace(identity, authenticated_at=dt.datetime.fromtimestamp(oauth[0], dt.UTC))
