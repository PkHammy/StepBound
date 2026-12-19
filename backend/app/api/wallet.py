from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.api.deps import get_current_user
from app.models import User

router = APIRouter()


class WalletOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    coins: int
    scrap: int
    boss_shards: int


@router.get("/wallet", response_model=WalletOut)
def get_wallet(user: User = Depends(get_current_user)) -> WalletOut:
    return WalletOut.model_validate(user)
