from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import read_session_user_id


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    uid = read_session_user_id(request)
    if uid is None:
        return None
    return db.get(User, uid)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = get_optional_user(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    return user
