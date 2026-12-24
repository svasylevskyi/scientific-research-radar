from datetime import UTC, datetime
from uuid import UUID
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from sqlalchemy.orm import sessionmaker
from fastapi.responses import JSONResponse
from app.services.rate_limit_service import RECOVERY_POLICIES, allowed, enforce
from app.schemas.password_reset import PasswordRecoveryRequest, PasswordResetRequest
from app.services.password_recovery_service import send_recovery, reset_password, notify_password_reset, RECOVERY_MESSAGE
from app.services.public_content_service import legal_document_version

from app.api.dependencies import AppSettings, AuthServiceDep, DbSession
from app.schemas.email_verification import RegistrationRead, VerificationRead, VerificationCode
from app.services.email_verification_service import EmailVerificationService
from app.schemas.auth import AuthResponse, LoginRequest, MessageResponse, RegisterRequest
from app.services.auth_service import (
    AuthenticationError,
    RefreshConflict,
    IssuedTokens,
)

router = APIRouter()


@router.post("/forgot-password", response_model=MessageResponse, status_code=202)
def forgot_password(payload: PasswordRecoveryRequest, request: Request, response: Response,
                    tasks: BackgroundTasks, db: DbSession, settings: AppSettings):
    response.headers["Cache-Control"] = "no-store"
    peer = request.client.host if request.client else "unknown"
    ip_ok = allowed(db, settings, "request-ip", peer, *RECOVERY_POLICIES["request-ip"])
    if not ip_ok:
        return MessageResponse(message=RECOVERY_MESSAGE)
    minute_ok = allowed(db, settings, "request-email-minute", str(payload.email), *RECOVERY_POLICIES["request-email-minute"])
    hour_ok = allowed(db, settings, "request-email-hour", str(payload.email), *RECOVERY_POLICIES["request-email-hour"])
    if ip_ok and minute_ok and hour_ok:
        tasks.add_task(send_recovery, sessionmaker(bind=db.get_bind()), settings, str(payload.email))
    return MessageResponse(message=RECOVERY_MESSAGE)


@router.post("/reset-password", response_model=MessageResponse)
def finish_password_reset(payload: PasswordResetRequest, request: Request, response: Response,
                          tasks: BackgroundTasks, db: DbSession, settings: AppSettings):
    response.headers["Cache-Control"] = "no-store"
    peer = request.client.host if request.client else "unknown"
    enforce(db, settings, "reset-ip", peer, *RECOVERY_POLICIES["reset-ip"])
    email = reset_password(db, payload.token, payload.password)
    _clear_refresh_cookie(response, settings)
    tasks.add_task(notify_password_reset, settings, email)
    return MessageResponse(message="Password reset successfully. Sign in with your new password.")


@router.post("/register", response_model=RegistrationRead, status_code=status.HTTP_202_ACCEPTED)
def register(
    payload: RegisterRequest,
    db: DbSession,
    settings: AppSettings,
) -> RegistrationRead:
    accepted_at = datetime.now(UTC)
    challenge, created = EmailVerificationService(db, settings).start(
        **payload.model_dump(exclude={"password_confirmation", "legal_agreement"}),
        legal_agreement_at=accepted_at,
        terms_version=legal_document_version(db, "terms"),
        privacy_version=legal_document_version(db, "privacy"),
    )
    return RegistrationRead(**VerificationRead.model_validate(challenge).model_dump(), new_challenge=created)


@router.post("/register/{challenge_id}/resend", response_model=VerificationRead)
def resend_registration(challenge_id: UUID, db: DbSession, settings: AppSettings):
    return EmailVerificationService(db, settings).resend(challenge_id)


@router.post("/register/{challenge_id}/confirm", response_model=AuthResponse, status_code=201)
def confirm_registration(challenge_id: UUID, payload: VerificationCode, response: Response,
                         db: DbSession, settings: AppSettings):
    issued = EmailVerificationService(db, settings).confirm(challenge_id, payload.code)
    _set_refresh_cookie(response, issued, settings)
    return _auth_response(issued)


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    response: Response,
    auth: AuthServiceDep,
    settings: AppSettings,
) -> AuthResponse:
    try:
        issued = auth.login(**payload.model_dump())
    except AuthenticationError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    _set_refresh_cookie(response, issued, settings)
    return _auth_response(issued)


@router.post("/refresh", response_model=AuthResponse)
def refresh(
    request: Request,
    response: Response,
    auth: AuthServiceDep,
    settings: AppSettings,
) -> AuthResponse:
    refresh_token = request.cookies.get(settings.refresh_cookie_name)
    if not refresh_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No active session")
    try:
        issued = auth.refresh(refresh_token)
    except RefreshConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc), headers={"Retry-After": "1"}) from exc
    except AuthenticationError as exc:
        rejected = JSONResponse(status_code=401, content={"detail": str(exc)})
        _clear_refresh_cookie(rejected, settings)
        return rejected
    _set_refresh_cookie(response, issued, settings)
    return _auth_response(issued)


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request,
    response: Response,
    auth: AuthServiceDep,
    settings: AppSettings,
) -> MessageResponse:
    refresh_token = request.cookies.get(settings.refresh_cookie_name)
    auth.logout(refresh_token)
    _clear_refresh_cookie(response, settings)
    return MessageResponse(message="Signed out")


def _auth_response(issued: IssuedTokens) -> AuthResponse:
    return AuthResponse(
        access_token=issued.access_token,
        expires_in=issued.access_expires_in,
        user=issued.user,
    )


def _set_refresh_cookie(response: Response, issued: IssuedTokens, settings: AppSettings) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=issued.refresh_token,
        expires=issued.refresh_expires_at,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,
        path="/api/v1/auth",
    )


def _clear_refresh_cookie(response: Response, settings: AppSettings) -> None:
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,
        path="/api/v1/auth",
    )
