"""Verify a preinstalled signup hook on the disposable Timebox project only."""

import json
import secrets
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = "eknjvuqvhktvzjfhuxpq"


def cli(*args):
    output = "--output-format" if args[0] == "config" else "-o"
    return json.loads(
        subprocess.check_output(
            ["supabase", *args, "--remote=" + PROJECT, output, "json"]
        )
    )


def check_database():
    result = cli(
        "db",
        "query",
        "--yes",
        """
        BEGIN READ ONLY;
        SELECT count(*) AS users,
            count(*) FILTER (WHERE email IN ('invited@example.org', 'uninvited@example.org')) AS fixtures,
            has_function_privilege('anon', 'public.timebox_probe_invite(jsonb)', 'execute') AS anon,
            has_function_privilege('authenticated', 'public.timebox_probe_invite(jsonb)', 'execute') AS signed_in,
            has_function_privilege('supabase_auth_admin', 'public.timebox_probe_invite(jsonb)', 'execute') AS admin,
            public.timebox_probe_invite('{"user":{"email":"invited@example.org","app_metadata":{"provider":"google"}}}') = '{}'::jsonb AS admitted,
            public.timebox_probe_invite('{"user":{"email":"uninvited@example.org","app_metadata":{"provider":"google"}}}') #>> '{error,http_code}' = '403' AS denied
        FROM auth.users
    """,
    )["rows"][0]
    users = result.pop("users")
    if result != {
        "fixtures": 0,
        "anon": False,
        "signed_in": False,
        "admin": True,
        "admitted": True,
        "denied": True,
    }:
        raise RuntimeError("Unexpected hook permissions, decisions or fixture accounts")
    return users


def main():
    diff = cli("config", "diff", "--workdir", Path(__file__).with_name("hosted"))
    if any(change["declared"] for change in diff["changes"]):
        raise RuntimeError("Install the test hook before running this check")
    before = check_database()
    key = next(
        entry["api_key"]
        for entry in cli("projects", "api-keys")
        if entry["type"] == "publishable"
    )
    for email in ("uninvited@example.org", "invited@example.org"):
        request = urllib.request.Request(
            f"https://{PROJECT}.supabase.co/auth/v1/signup",
            headers={"apikey": key, "Content-Type": "application/json"},
            data=json.dumps(
                {
                    "email": email,
                    "password": secrets.token_urlsafe(30),
                    "data": {"provider": "google", "invited": True},
                }
            ).encode(),
        )
        try:
            urllib.request.urlopen(request, timeout=15).close()
        except urllib.error.HTTPError as error:
            if (
                error.code != 403
                or json.load(error).get("msg") != "Timebox proof: invitation required"
            ):
                raise
        else:
            raise RuntimeError("Unexpected signup success")
    if check_database() != before:
        raise RuntimeError("User count changed")
    print(
        "Hook permissions and Google fixtures passed. Both password signups rejected; no new users."
    )


if __name__ == "__main__":
    main()
