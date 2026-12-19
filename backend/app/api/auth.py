"""Phase 1 app sign-in: dev-login only (gated by ENABLE_MOCK_PROVIDER)."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.config import get_settings
from app.db import get_db
from app.models import User
from app.security import clear_session_cookie, set_session_cookie

router = APIRouter()


class DevLoginIn(BaseModel):
    email: EmailStr


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    created_at: datetime


def _get_or_create_user(db: Session, email: str) -> User:
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if user is not None:
        return user
    user = User(email=email)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # concurrent first login with the same email
        db.rollback()
        return db.execute(select(User).where(User.email == email)).scalar_one()
    db.refresh(user)
    return user


@router.post("/dev-login", response_model=UserOut)
def dev_login(body: DevLoginIn, response: Response, db: Session = Depends(get_db)) -> User:
    if not get_settings().enable_mock_provider:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    user = _get_or_create_user(db, body.email.lower())
    set_session_cookie(response, user.id)
    return user


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout() -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response)
    return response
