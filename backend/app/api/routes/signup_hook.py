import base64

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from standardwebhooks.webhooks import Webhook, WebhookVerificationError

from app.core.time import utc_now
from app.db.session import get_engine
from app.models.account import Invitation
from app.services.accounts import AccessDenied, current_invitation, normalize_email


def include_signup_hook(app: FastAPI, secret: str) -> None:
    prefix = "v1,whsec_"
    try:
        encoded = secret.removeprefix(prefix)
        key = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
        if not secret.startswith(prefix) or len(key) < 24:
            raise ValueError
    except ValueError:
        raise RuntimeError("Invitations require a valid SUPABASE_SIGNUP_HOOK_SECRET") from None
    verifier = Webhook(key)

    async def signed_event(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 65536:
                raise HTTPException(413, "Event too large")
            body.extend(chunk)
        try:
            return verifier.verify(bytes(body), dict(request.headers))
        except (WebhookVerificationError, ValueError, RecursionError):
            raise HTTPException(401, "Invalid signup event") from None

    @app.post("/auth/before-user-created")
    def before_user_created(event=Depends(signed_event)):
        denied = JSONResponse(
            {"error": {"http_code": 403, "message": "Invitation required"}}, status_code=403
        )
        try:
            user = event["user"]
            if (
                event["metadata"]["name"] != "before-user-created"
                or user["app_metadata"]["provider"] != "google"
                or user["is_anonymous"] is not False
            ):
                return denied
            email = normalize_email(user["email"])
        except (AccessDenied, TypeError, KeyError):
            return denied
        with Session(get_engine()) as db:
            if not current_invitation(db.get(Invitation, email), utc_now()):
                return denied
        return {}
