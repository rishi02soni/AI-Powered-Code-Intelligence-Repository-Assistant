from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from meridian.db.session import get_session
from meridian.services.auth import authenticate_customer, issue_access_token, read_access_token

router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer()


class LoginRequest(BaseModel):
    username: str = Field(max_length=120)
    password: str = Field(max_length=128)


@router.post("/login")
def login(request: LoginRequest, db: Annotated[Session, Depends(get_session)]) -> dict[str, str]:
    customer = authenticate_customer(db, request.username, request.password)
    if customer is None:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = issue_access_token(customer.id)
    return {"access_token": token, "token_type": "bearer"}


def current_customer(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> str:
    try:
        return read_access_token(credentials.credentials)
    except InvalidTokenError as error:
        raise HTTPException(status_code=401, detail="Invalid access token") from error
