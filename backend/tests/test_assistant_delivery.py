"""Offline push simulation. No sockets, signing keys or live providers."""

import datetime as dt
import json
from uuid import uuid4

import pytest

from app.services import assistant_delivery as delivery
from app.services import assistant_notifications as inbox
from app.services import assistant_push as push
from app.services import command_receipts
from tests.test_assistant import isolated_assistant  # noqa: F401
from tests.test_assistant_notifications import chat, create, ref  # noqa: F401


class Simulator:
    def __init__(self, monkeypatch):
        self.now = delivery.utc_now()
        monkeypatch.setattr(delivery, "enabled", lambda: True)
        monkeypatch.setattr(push, "configured", lambda platform: True)
        monkeypatch.setattr(delivery, "utc_now", lambda: self.now)
        self.devices = {}

    def send(self, platform, action, **kwargs):
        data = self.devices.setdefault(
            platform, dict(installation=uuid4(), binding=uuid4(), platform=platform)
        )
        return delivery.change(delivery.DeviceChange(**data, action=action, **kwargs))

    def add(self, platform):
        self.send(platform, "join")
        address = {"token": "a" * 64}
        if platform == "web":
            address = {
                "endpoint": "https://fcm.googleapis.com/fcm/send/example",
                "keys": {"auth": "a" * 22, "p256dh": "b" * 87},
            }
        self.send(platform, "enable", address=address)
        self.send(platform, "away")

    def next(self):
        return delivery.claim(lambda _: True)


@pytest.fixture
def sim(client, monkeypatch):
    return Simulator(monkeypatch)


def test_gate_without_credentials_preserves_inbox(client, chat):
    body = dict(installation=str(uuid4()), binding=str(uuid4()), platform="web")
    result = client.post("/assistant/delivery", json=dict(body, action="join")).json()
    assert not result["available"] and not result["subscribed"]
    assert client.post("/assistant/delivery", json=dict(body, action="enable")).status_code == 503
    key = create(chat, "Hello")
    assert inbox.snapshot()["items"][0]["id"] == key


@pytest.mark.parametrize("mode", ["full", "summary", "hidden"])
@pytest.mark.parametrize("platform", ["web", "android", "ios"])
def test_privacy_claim_reconciliation_and_withdrawal(sim, chat, mode, platform):
    sim.add(platform)
    sim.send(platform, "preview", preview=mode)
    create(chat, "Don't notify me about my diary")
    key = create(chat, "Secret", ask=dict(kind="single", prompt="Secret prompt", options=["Tea", "Coffee"]))
    (packet,) = sim.next()
    data = packet[2].data
    assert data["badge"] == 1 and data["id"] == key
    assert ("Secret" in json.dumps(data)) == (mode == "full")
    assert ("reply" in data["actions"]) == (mode != "hidden")
    assert "diary" not in json.dumps(data)
    assert not sim.next()
    delivery.complete(packet, "accepted")
    sim.send(platform, "display", id=key, version=data["version"])
    item, private = inbox.snapshot()["items"]
    assert item["unread"] and private["unread"]
    inbox.act("read", [ref(item)], None, None, None)
    (withdrawal,) = sim.next()
    assert withdrawal[2].data["withdraw"] and not withdrawal[2].data["text"]
    delivery.complete(withdrawal, "accepted")
    assert not sim.next()
    assert inbox.snapshot()["items"][0]["section"] == "attention"


def test_foreground_wins_and_origin_gets_one_retry(sim, chat):
    for platform in ("android", "ios", "web"):
        sim.add(platform)
    sim.send("web", "join")
    key = create(chat, "Current")
    assert not sim.next()
    assert command_receipts.receipts(installation=sim.devices["ios"]["installation"])[0]["suppress_banner"]
    assert not command_receipts.receipts(installation=sim.devices["web"]["installation"])[0].get(
        "suppress_banner"
    )
    command_receipts.delivered(key)
    sim.send("web", "away")
    sim.send("ios", "away")
    key = create(chat, "Next")
    with delivery.assistant_storage.write_session("notifications") as db:
        job = db.get(delivery.AssistantCommand, key)
        job.request = {**job.request, "installation": str(sim.devices["android"]["installation"])}
        db.commit()
    (first,) = sim.next()
    assert first[2].platform == "android"
    delivery.complete(first, "retry")
    assert not sim.next()
    sim.now += dt.timedelta(seconds=6)
    (second,) = sim.next()
    assert second[2].data == first[2].data
    delivery.complete(second, "expired")
    (third,) = sim.next()
    assert third[2].platform != "android"
    delivery.complete(third, "accepted")
    delivery.complete(first, "expired")
    assert not sim.next()


def test_rotation_ignores_late_provider_callback_and_revoke(sim, chat):
    sim.add("ios")
    create(chat, "First")
    (first,) = sim.next()
    sim.send("ios", "enable", address={"token": "b" * 64})
    delivery.complete(first, "expired")
    create(chat, "Second")
    (second,) = sim.next()
    assert second[2].address["token"] == "b" * 64
    sim.send("ios", "revoke")
    delivery.complete(second, "accepted")
    create(chat, "Third")
    assert not sim.next()


@pytest.mark.parametrize(
    "host", ["localhost", "example.com", "fcm.googleapis.com@127.0.0.1", "web.push.apple.com:22"]
)
def test_web_subscription_restricts_destinations(host):
    assert not push.validate(
        "web", {"endpoint": f"https://{host}/push", "keys": {"auth": "a" * 22, "p256dh": "b" * 87}}
    )


@pytest.mark.parametrize("change", ["preview", "read", "revoke", "foreground", "rotate"])
def test_recheck_before_provider_receives_a_queued_preview(sim, chat, change):
    sim.add("android")
    sim.send("android", "preview", preview="full")
    create(chat, "Sensitive update")
    (lease,) = sim.next()
    assert delivery.current(lease)
    if change == "preview":
        sim.send("android", "preview", preview="hidden")
    elif change == "read":
        inbox.act("read", [ref(inbox.snapshot()["items"][0])], None, None, None)
    elif change == "rotate":
        sim.send("android", "enable", address={"token": "f" * 64})
    else:
        sim.send("android", "join" if change == "foreground" else "revoke")
    assert not delivery.current(lease)
    delivery.complete(lease, "failed")
    assert not sim.next()


def test_losing_client_cannot_claim_on_behalf_of_an_inactive_winner(sim, chat):
    sim.add("android")
    sim.add("ios")
    sim.send("ios", "join")
    create(chat, "Result")
    assert command_receipts.receipts(installation=sim.devices["android"]["installation"])[0][
        "suppress_banner"
    ]
    sim.now += delivery.ACTIVE + dt.timedelta(seconds=1)
    (lease,) = sim.next()
    assert delivery.current(lease)
    delivery.complete(lease, "unknown")
    assert not sim.next()


def test_explicit_retry_is_bounded_and_only_one_foreground_fallback(sim, chat):
    sim.add("android")
    sim.add("ios")
    create(chat, "Result")
    for _ in range(3):
        (lease,) = sim.next()
        delivery.complete(lease, "retry")
        sim.now += dt.timedelta(seconds=11)
    assert not sim.next()
    sim.send("android", "join")
    assert not command_receipts.receipts(installation=sim.devices["android"]["installation"])[0].get(
        "suppress_banner"
    )
    assert command_receipts.receipts(installation=sim.devices["ios"]["installation"])[0]["suppress_banner"]


@pytest.mark.parametrize("platform", ["android", "ios", "web"])
def test_transports_use_only_the_prepared_payload(sim, chat, platform, monkeypatch, tmp_path, caplog):
    from unittest.mock import Mock

    import pywebpush
    from google.oauth2.service_account import Credentials

    sim.add(platform)
    create(chat, "Sensitive text")
    (lease,) = sim.next()
    packet = lease[2]
    assert "Sensitive text" not in json.dumps(packet.data)
    assert "token" not in repr(packet)
    if platform == "android":
        monkeypatch.setenv("TIMEBOX_FCM_CREDENTIALS", "fixture")
        auth = Mock(token="secret", project_id="fixture")
        monkeypatch.setattr(Credentials, "from_service_account_file", Mock(return_value=auth))
        post = Mock(return_value=push.httpx.Response(429))
        monkeypatch.setattr(push.httpx, "post", post)
        assert push.send(packet) == "retry"
        wire = post.call_args.kwargs["json"]["message"]
        assert "notification" not in wire
        assert wire["android"]["collapse_key"] == packet.topic
        assert json.loads(wire["data"]["timebox"]) == packet.data
    elif platform == "ios":
        key = tmp_path / "fixture"
        key.write_text("fixture")
        for name in ("KEY_ID", "TEAM_ID", "TOPIC"):
            monkeypatch.setenv("TIMEBOX_APNS_" + name, "fixture")
        monkeypatch.setenv("TIMEBOX_APNS_KEY", str(key))
        monkeypatch.setattr(push.jwt, "encode", Mock(return_value="secret"))
        post = Mock(return_value=push.httpx.Response(400, json={"reason": "BadDeviceToken"}))
        monkeypatch.setattr(push.httpx.HTTPTransport, "handle_request", post)
        assert push.send(packet) == "expired"
        request = post.call_args.args[0]
        assert request.headers["apns-collapse-id"] == packet.topic
        assert json.loads(request.content) == {"aps": {"content-available": 1}, "timebox": packet.data}
    else:
        monkeypatch.setenv("TIMEBOX_VAPID_PRIVATE_KEY", "secret")
        monkeypatch.setenv("TIMEBOX_VAPID_SUBJECT", "mailto:fixture@example.invalid")
        post = Mock(return_value=push.httpx.Response(201))
        monkeypatch.setattr(pywebpush, "webpush", post)
        assert push.send(packet) == "accepted"
        assert post.call_args.kwargs["headers"]["Topic"] == packet.topic
        assert json.loads(post.call_args.kwargs["data"]) == packet.data
    post.side_effect = TimeoutError("secret")
    assert push.send(packet) == "unknown"
    assert all(x not in caplog.text for x in ("secret", "Sensitive text", "a" * 64))


def test_editing_a_private_request_keeps_it_private(sim, chat):
    sim.add("web")
    key = create(chat, "Keep this private", status="queued")
    item = inbox.snapshot()["items"][0]
    inbox.act("edit", [ref(item)], "Edited", None, None)
    assert command_receipts.is_private(command_receipts.get(key))
    command_receipts.finish(command_receipts.claim(), [], "Interrupted")
    assert not sim.next()


def test_retry_from_a_system_copy_can_only_create_one_new_run(sim, chat):
    from fastapi import HTTPException

    sim.add("ios")
    create(chat, "Failed request", status="interrupted")
    (lease,) = sim.next()
    assert lease[2].data["actions"] == ["retry"]
    delivery.complete(lease, "accepted")
    (item,) = inbox.snapshot()["items"]
    new_id = uuid4()
    inbox.act("retry", [ref(item)], None, new_id, None)
    with pytest.raises(HTTPException, match="changed"):
        inbox.act("retry", [ref(item)], None, uuid4(), None)
    (withdrawal,) = sim.next()
    assert withdrawal[2].data["withdraw"]
    assert command_receipts.claim().run_id == str(new_id)
    assert not command_receipts.claim()
