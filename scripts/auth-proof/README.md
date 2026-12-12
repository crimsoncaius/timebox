# Timebox authentication proof (#344)

## Integrated planner review (#346–349, #352)

Run from `backend/` with development dependencies installed, Docker running and `npm ci` already run in `frontend/`:

```sh
.venv/bin/python -m scripts.check_account_cutover
.venv/bin/python -m scripts.review_accounts
```

The first command creates and removes a PostgreSQL 17 container. It tests synthetic accounts via FastAPI and a restricted, single-connection pool. It checks owner verification, foreign keys, duplicate names and dates, overlapping timers, transactions, missing authentication, disabled row security, suspension, pending deletion, nested task references and project reordering. The provider dependency is replaced only in the test client. Run `DATABASE_URL=sqlite:///:memory: .venv/bin/python -m pytest tests/test_supabase_auth.py tests/test_accounts.py` separately for offline identity and invite checks.

The second command requires a Supabase CLI session for the disposable `timebox-auth-test` project and free ports 4174 and 18053. It reads the publishable key and the two existing verified Google test addresses, creates local invitations in a fresh container, and serves the web app at `http://127.0.0.1:4174/`. Stop with Ctrl+C to discard the local planners. Stop the standalone web proof first because it uses the same callback. No production database or owner binding is required.

On December 12, 2026, Google login opened Day. Account A saved a Battle Plan task and reloaded. After Settings → Sign out, B saw an empty list, saved a different task and reloaded. A signed back in and saw only its original task. Both account journals had null snapshots after logout. Pending changes are retained only under their internal account ID.

To use the same running planner from an emulator, follow the [Android sign-in review](../../android/README.md#google-sign-in-review-353). The standalone Android proof below tests identity, not the planner.

This is not a deployment procedure. `app.multi_user:create_app` requires the restricted database and active row security on all 31 planner tables. The default API, web and Android builds remain single-user. Do not point a legacy client or API at a converted database. Calendar, assistant routes, background workers, administrator controls and production migration are not enabled by this review.

Run `uv run scripts/auth-proof/probe.py` from the repository root with Docker Compose available. It creates two disposable local GoTrue v2.199.0 / PostgreSQL 17 stacks in sequence with temporary keys and loopback ports. Each is removed after its run. Exit 2 reports contract mismatches; an assertion or runtime failure is a broken run, not a completed assessment.

**Test only.** Never deploy this configuration. It auto-confirms passwords, uses a fixed email allowlist and deliberately tests an unsafe audience override. It does not connect to the Timebox API, production data, Google or an MCP client.

## Results on December 12, 2026

Both runs rejected an uninvited signup and issued separate grants to two auto-confirmed password accounts using one dynamically registered public client. S256 PKCE, code replay rejection, signed subject/client checks and userinfo passed. Revoking the first grant blocked its refresh (`400 refresh_token_not_found`) while the second refreshed successfully. The revoked access token still passed offline signature, issuer, expiry and original audience checks. Offline verification alone cannot establish live authorization.

| Configuration | Requested resource | Initial audience | Refreshed audience |
| --- | --- | --- | --- |
| Default | Timebox for both accounts | `authenticated` for both | `authenticated` |
| Constant hook | Timebox first, other service second | Timebox for both | Timebox for the other service |

The hook saw neither resource URL in its input at issuance or refresh. Setting a fixed audience is not resource binding. Discovery advertised neither `timebox` scope nor an introspection endpoint. The probe checks JWT audiences offline, not the existing MCP verifier's live introspection response. Neither configuration meets the current contract. This is not a claim about every possible provider configuration.

## Separate assistant issuer (local proof only)

See the [MCP SDK exercise](assistant/README.md) for registration, consent, permission and revocation checks.

With Node 22 LTS, Docker Compose and uv, run from the repository root:

```sh
npm ci --prefix scripts/auth-proof/assistant --ignore-scripts
PYTHONPATH=plugins/timebox uv run --project plugins/timebox --frozen python scripts/auth-proof/assistant_probe.py
```

The local issuer checks the Supabase `/user` response at login and consent. It issues opaque tokens for a single resource. The probe exercises OAuth discovery, two dynamically registered public clients, PKCE verifier rejection, and the existing `OwnerTokenVerifier` against a live loopback introspection endpoint. It sets the expected owner separately for each assertion and overrides only the HTTPS endpoint location for local HTTP. It does not turn the verifier into a multi-user gateway.

The run rejected a wrong resource at authorization and refresh, a mismatched verifier audience or owner, and a Supabase token presented as an assistant token. Both clients requested write access. Without explicit simulated approval the token retained only `timebox`, including after refresh. Approval added `timebox.write`. Revoking a rotated refresh token invalidated the original and renewed access tokens without affecting the other client or account.

Do not deploy this fixture. It uses development keys, in-memory storage, scripted consent and password test accounts. A production issuer needs durable grants, restricted registration, a real consent screen and account status checks. Timebox still needs to enforce scopes at tool and API boundaries. No hosted cost or capacity was tested.

## Google sign-in results

Two [web](web/README.md) checks and seven [Android](android/README.md) JVM tests passed with synthetic responses. Against a disposable hosted Supabase project, web Google PKCE returned the same Google subject on repeat sign-in and a different subject for a second account. On Android 14, an expired callback was rejected. A fresh attempt succeeded and repeat sign-in matched both the Supabase user and Google subject fingerprints. The second-account Android check was skipped, not passed.

The Android fingerprint pair matched exactly one of the two hosted Google identities created during the web test. The stored Google provider ID matched the identity's `sub`. This is not a planner isolation test. Do not migrate owner data based on this proof.

## Hosted signup rejection

Only for the disposable `timebox-auth-test` project. The hook blocks new accounts except a synthetic Google fixture. It does not affect existing accounts, consume invitations or enforce access to Timebox. Use the dedicated workdir below so unrelated settings cannot be pushed. Check the diff before confirming: only the before-user-created hook should change.

```sh
ref=eknjvuqvhktvzjfhuxpq
supabase db query --remote="$ref" --file scripts/auth-proof/hosted-invite.sql
supabase config diff --remote="$ref" --workdir scripts/auth-proof/hosted
supabase config push --remote="$ref" --workdir scripts/auth-proof/hosted
```

After installation, rerun only `python3 scripts/auth-proof/hosted_invite.py`. It checks the hook configuration and permissions, exercises synthetic invited and uninvited Google events in a read-only transaction, and submits two password signups with editable metadata claiming an invitation and Google provider. Both received the hook's HTTP 403, even for the allowlisted email. Neither account existed afterward. This was not a live third Google login. Disable the test hook before testing a real invite flow.
