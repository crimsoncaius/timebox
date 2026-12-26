"""System transports. Only receive a prepared preview. Never log provider responses."""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import jwt


def configured(platform):
    required = {
        "android": ("FCM_CREDENTIALS",),
        "ios": ("APNS_KEY", "APNS_KEY_ID", "APNS_TEAM_ID", "APNS_TOPIC"),
        "web": ("VAPID_PRIVATE_KEY", "VAPID_PUBLIC_KEY", "VAPID_SUBJECT"),
    }
    return all(os.getenv("TIMEBOX_" + key) for key in required[platform])


def validate(platform, address):
    import re

    if platform == "web":
        endpoint = address.get("endpoint", "")
        keys = address.get("keys")
        if not isinstance(endpoint, str) or not isinstance(keys, dict) or len(endpoint) > 2048:
            return False
        try:
            parsed = urlsplit(endpoint)
            # Never allow a submitted subscription to turn into a general HTTP request.
            return (
                parsed.scheme == "https"
                and parsed.netloc
                in {
                    "fcm.googleapis.com",
                    "updates.push.services.mozilla.com",
                    "web.push.apple.com",
                }
                and parsed.path.startswith("/")
                and not parsed.fragment
                and all(
                    isinstance(keys.get(k), str) and re.fullmatch(r"[\w-]{12,120}={0,2}", keys[k], re.ASCII)
                    for k in ("auth", "p256dh")
                )
            )
        except ValueError:
            return False
    pattern = r"[0-9a-fA-F]{32,512}" if platform == "ios" else r"[\w:.-]{32,4096}"
    return isinstance(address.get("token"), str) and bool(re.fullmatch(pattern, address["token"], re.ASCII))


@dataclass(frozen=True)
class Packet:
    platform: str
    address: dict = field(repr=False)
    data: dict = field(repr=False)

    @property
    def topic(self):
        return hashlib.sha256(self.data["id"].encode()).hexdigest()[:32]


def status(code):
    if 200 <= code < 300:
        return "accepted"
    if code in (404, 410):
        return "expired"
    return "retry" if code in (408, 429) or code >= 500 else "failed"


def _fcm(packet):
    from google.auth.transport.requests import Request
    from google.oauth2.service_account import Credentials

    auth = Credentials.from_service_account_file(
        os.environ["TIMEBOX_FCM_CREDENTIALS"], scopes=["https://www.googleapis.com/auth/firebase.messaging"]
    )
    auth.refresh(Request())
    message = {
        "token": packet.address["token"],
        "data": {"timebox": json.dumps(packet.data, ensure_ascii=False)},
        "android": {"priority": "high", "ttl": "300s", "collapse_key": packet.topic},
    }
    response = httpx.post(
        f"https://fcm.googleapis.com/v1/projects/{auth.project_id}/messages:send",
        headers={"Authorization": f"Bearer {auth.token}"},
        json={"message": message},
        timeout=8,
    )
    return status(response.status_code)


def _apns(packet):
    # Deliver data to the app. Only the installation holding this login's
    # binding may create a local alert or set the badge.
    token = jwt.encode(
        {"iss": os.environ["TIMEBOX_APNS_TEAM_ID"], "iat": int(time.time())},
        Path(os.environ["TIMEBOX_APNS_KEY"]).read_bytes(),
        algorithm="ES256",
        headers={"kid": os.environ["TIMEBOX_APNS_KEY_ID"]},
    )
    host = "api.sandbox.push.apple.com" if os.getenv("TIMEBOX_APNS_SANDBOX") == "1" else "api.push.apple.com"
    # Avoid the client request log, which would include the device token in the URL.
    with httpx.HTTPTransport(http2=True) as transport:
        request = httpx.Request(
            "POST",
            f"https://{host}/3/device/{packet.address['token']}",
            extensions={"timeout": httpx.Timeout(8).as_dict()},
            headers={
                "authorization": f"bearer {token}",
                "apns-topic": os.environ["TIMEBOX_APNS_TOPIC"],
                "apns-collapse-id": packet.topic,
                "apns-priority": "5",
                "apns-push-type": "background",
                "apns-expiration": str(int(time.time()) + 300),
            },
            json={"aps": {"content-available": 1}, "timebox": packet.data},
        )
        result = transport.handle_request(request)
        try:
            result.read()
        finally:
            result.close()
    if result.status_code == 400 and result.json().get("reason") in (
        "BadDeviceToken",
        "DeviceTokenNotForTopic",
    ):
        return "expired"
    return status(result.status_code)


def _web(packet):
    import requests
    from pywebpush import WebPushException, webpush

    class Direct(requests.Session):
        def request(self, method, url, **kwargs):
            return super().request(method, url, **{**kwargs, "allow_redirects": False})

    with Direct() as client:
        try:
            response = webpush(
                subscription_info=packet.address,
                data=json.dumps(packet.data, ensure_ascii=False),
                vapid_private_key=os.environ["TIMEBOX_VAPID_PRIVATE_KEY"],
                vapid_claims={"sub": os.environ["TIMEBOX_VAPID_SUBJECT"]},
                ttl=300,
                timeout=8,
                headers={"Topic": packet.topic},
                requests_session=client,
            )
        except WebPushException as error:
            if error.response is None:
                return "failed"
            response = error.response
    return status(response.status_code)


def send(packet):
    try:
        if not validate(packet.platform, packet.address):
            return "expired"
        return {"android": _fcm, "ios": _apns, "web": _web}[packet.platform](packet)
    except Exception:
        # A timeout is ambiguous. Only explicit transient responses are retried.
        return "unknown"
