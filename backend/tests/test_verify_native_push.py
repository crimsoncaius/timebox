"""The launcher must never inherit an unrelated deployment or enable extra transports."""

import pytest

from app.services import assistant_push
from scripts.verify_native_push import ANDROID, AUTH, IOS, REVIEW, environment


@pytest.fixture
def staging(tmp_path):
    placeholder = tmp_path / "empty"
    placeholder.touch()
    return {
        "TIMEBOX_PUSH_TEST_PROJECT": "x" * 20,
        "TIMEBOX_PUSH_TEST_PUBLISHABLE_KEY": "sb_publishable_fixture",
        "TIMEBOX_PUSH_TEST_EMAIL": "fixture@example.invalid",
        "TIMEBOX_FCM_CREDENTIALS": str(placeholder),
        "TIMEBOX_APNS_KEY": str(placeholder),
        "TIMEBOX_APNS_KEY_ID": "fixture",
        "TIMEBOX_APNS_TEAM_ID": "fixture",
        "DATABASE_URL": "unrelated",
        "TIMEBOX_VAPID_PUBLIC_KEY": "unrelated",
        "TIMEBOX_POSTHOG_TOKEN": "unrelated",
        "TIMEBOX_ADMIN_ACCOUNT_ID": "unrelated",
    }


def test_default_ignores_all_provider_inputs(staging):
    env = environment(None, staging)
    assert all(env.get(name) != value for name, value in staging.items())
    assert all(env[name] == "offline" for name in ANDROID + IOS)
    assert not set(AUTH).intersection(env)


@pytest.mark.parametrize("target", ["android", "ios", "both"])
def test_live_allows_only_selected_platforms(target, staging):
    from unittest.mock import patch

    env = environment(target, staging)
    assert "unrelated" not in env.values()
    with patch.dict("os.environ", env, clear=True):
        assert assistant_push.configured("android") == (target != "ios")
        assert assistant_push.configured("ios") == (target != "android")
        assert not assistant_push.configured("web")
    if target != "android":
        assert REVIEW.items() <= env.items()
    else:
        assert not (set(IOS) | set(REVIEW)).intersection(env)


@pytest.mark.parametrize("name", AUTH + ANDROID + IOS)
def test_incomplete_live_setup_fails_without_exposing_values(name, staging):
    del staging[name]
    with pytest.raises(ValueError, match=name) as error:
        environment("both", staging)
    assert not any(value in str(error.value) for value in staging.values())


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TIMEBOX_APNS_TOPIC", "com.timebox.ios"),
        ("TIMEBOX_APNS_SANDBOX", "0"),
        ("TIMEBOX_FCM_CREDENTIALS", "relative.json"),
        ("TIMEBOX_APNS_KEY", "/no-such-timebox-file.p8"),
        ("TIMEBOX_PUSH_TEST_EMAIL", "invalid"),
        ("TIMEBOX_PUSH_TEST_PROJECT", "invalid"),
        ("TIMEBOX_PUSH_TEST_PUBLISHABLE_KEY", "invalid"),
        ("TIMEBOX_NOTIFICATION_CENTRE", "0"),
        ("TIMEBOX_ASSISTANT_PUSH", "0"),
    ],
)
def test_rejects_unsafe_live_configuration(name, value, staging):
    with pytest.raises(ValueError):
        environment("both", staging | {name: value})
