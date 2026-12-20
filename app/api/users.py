from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import BindRequest, BindResponse, UserOut
from app.db.models import User, UserStatus
from app.dependencies import get_binding_service, get_session

router = APIRouter(prefix="/api/users", tags=["users"])


@router.post("/bind", response_model=BindResponse, status_code=202)
async def bind_user(
    payload: BindRequest,
    session: AsyncSession = Depends(get_session),
    service=Depends(get_binding_service),
):
    user = User(
        full_name=payload.full_name,
        phone=payload.phone,
        inn=payload.inn,
        permissions=payload.permissions,
        status=UserStatus.PENDING,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)

    service.start_bind(user.id)
    return BindResponse(user_id=user.id, status=user.status.value)


@router.get("/{inn}", response_model=UserOut)
async def get_user_by_inn(inn: str, session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(User).where(User.inn == inn))
    user = result.scalars().first()
    if user is None:
        raise HTTPException(status_code=404, detail="пользователь не найден")
    return _to_out(user)


@router.get("/by-id/{user_id}", response_model=UserOut)
async def get_user_by_id(user_id: int, session: AsyncSession = Depends(get_session)):
    user = await session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="пользователь не найден")
    return _to_out(user)


def _to_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        full_name=user.full_name,
        phone=user.phone,
        inn=user.inn,
        status=user.status.value,
        permissions=user.permissions or [],
        confirmed_permissions=user.confirmed_permissions,
        application_id=user.application_id,
        error_text=user.error_text,
    )
