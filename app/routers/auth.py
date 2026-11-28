"""Authentication and identity HTTP routes routed exclusively through AuthTenancyFacade."""
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.auth_tenancy.api import AuthTenancyFacade
from app.database import get_db
from app.dependencies import get_current_user
from app.schemas.usuario import (
    LoginForm,
    TokenRespuesta,
    UsuarioCrear,
    UsuarioCrearConEmpresa,
    UsuarioRespuesta,
)

router = APIRouter(tags=["Autenticación"])


def _to_token_response(auth_dto: Any) -> TokenRespuesta:
    return TokenRespuesta(
        access_token=auth_dto.access_token,
        token_type=auth_dto.token_type,
        usuario=UsuarioRespuesta.model_validate(auth_dto.usuario),
    )


@router.post("/registro", response_model=TokenRespuesta, status_code=status.HTTP_201_CREATED)
def registro(data: UsuarioCrear, request: Request, db: Session = Depends(get_db)):
    client_ip = request.client.host if request.client else "unknown"
    auth_dto = AuthTenancyFacade.registrar_usuario(data=data, db=db, ip=client_ip)
    return _to_token_response(auth_dto)


@router.post(
    "/auth/registro-completo",
    response_model=TokenRespuesta,
    status_code=status.HTTP_201_CREATED,
)
def registro_completo(
    data: UsuarioCrearConEmpresa,
    request: Request,
    db: Session = Depends(get_db),
):
    client_ip = request.client.host if request.client else "unknown"
    auth_dto = AuthTenancyFacade.registrar_usuario_con_empresa(data=data, db=db, ip=client_ip)
    return _to_token_response(auth_dto)


@router.post("/token", response_model=TokenRespuesta)
def login(data: LoginForm, request: Request, db: Session = Depends(get_db)):
    # Acepta JSON (no form-data) para compatibilidad con el frontend React
    client_ip = request.client.host if request.client else "unknown"
    auth_dto = AuthTenancyFacade.login_usuario(
        email=data.email,
        password=data.password,
        db=db,
        ip=client_ip,
    )
    return _to_token_response(auth_dto)


@router.get("/me", response_model=UsuarioRespuesta)
def me(
    current_user: Any = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return AuthTenancyFacade.obtener_perfil_usuario(
        usuario_id=current_user.id,
        empresa_id=current_user.empresa_id,
        db=db,
    )
