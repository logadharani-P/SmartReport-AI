"""Authentication endpoints: register, login, logout, me, profile, password."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import (
    bearer_scheme,
    clear_auth_cookie,
    extract_token,
    get_current_user,
    serialize_user,
    set_auth_cookie,
    user_from_token,
)
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.core.security import create_access_token, hash_password, verify_password
from app.database.session import get_db
from app.models.user import User
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    PasswordChangeRequest,
    ProfileUpdateRequest,
    RegisterRequest,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _find_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.lower()).limit(1))


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth:register", 10, 3600))],
)
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    if _find_user_by_email(db, payload.email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists. Try logging in instead.",
        )
    user = User(
        full_name=payload.full_name,
        email=payload.email,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token, _ = create_access_token(user.id, user.token_version)
    set_auth_cookie(response, token)
    return AuthResponse(user=serialize_user(db, user), access_token=token)


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(rate_limit("auth:login", 15, 60))],
)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    user = _find_user_by_email(db, payload.email)
    # Always run a hash verification to keep timing similar for unknown accounts.
    stored_hash = user.password_hash if user is not None else "$argon2id$v=19$m=65536,t=3,p=4$c29tZXNhbHRzYWx0$aGFzaGZvcnRpbWluZ29ubHk"
    valid = verify_password(payload.password, stored_hash)
    if user is None or not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )
    token, _ = create_access_token(user.id, user.token_version)
    set_auth_cookie(response, token)
    return AuthResponse(user=serialize_user(db, user), access_token=token)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    credentials=Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> dict:
    # Invalidate all existing tokens for this account, then clear the cookie.
    token = extract_token(request, credentials)
    user = user_from_token(db, token)
    if user is not None:
        user.token_version += 1
        db.commit()
    clear_auth_cookie(response)
    return {"detail": "Logged out successfully."}


@router.get("/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> UserOut:
    return serialize_user(db, current_user)


@router.put("/profile", response_model=UserOut)
def update_profile(
    payload: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserOut:
    current_user.full_name = payload.full_name
    db.commit()
    db.refresh(current_user)
    return serialize_user(db, current_user)


@router.post("/change-password", response_model=AuthResponse)
def change_password(
    payload: PasswordChangeRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthResponse:
    if not verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your current password is incorrect.",
        )
    current_user.password_hash = hash_password(payload.new_password)
    db.commit()
    # Issue a fresh token; token_version bump invalidates every other session.
    current_user.token_version += 1
    db.commit()
    db.refresh(current_user)
    token, _ = create_access_token(current_user.id, current_user.token_version)
    set_auth_cookie(response, token)
    return AuthResponse(user=serialize_user(db, current_user), access_token=token)
