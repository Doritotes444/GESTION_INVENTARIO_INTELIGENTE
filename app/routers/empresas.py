"""Tenant company HTTP routes routed exclusively through AuthTenancyFacade."""
import os
import secrets
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.auth_tenancy.api import AuthTenancyFacade
from app.database import get_db
from app.dependencies import get_current_user
from app.schemas.empresa import EmpresaCrear, EmpresaRespuesta

router = APIRouter(prefix="/empresas", tags=["Empresas"])


def _check_superadmin(x_superadmin_key: str = Header(default=None, alias="x-superadmin-key")):
    key = os.getenv("SUPERADMIN_KEY")
    if not key or not x_superadmin_key or not secrets.compare_digest(x_superadmin_key, key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Clave de superadmin inválida",
        )


@router.post(
    "/",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_check_superadmin)],
)
def crear_empresa(data: EmpresaCrear, db: Session = Depends(get_db)):
    empresa = AuthTenancyFacade.crear_empresa(data=data, db=db)
    return {
        "mensaje": "Empresa creada exitosamente",
        "empresa": EmpresaRespuesta.model_validate(empresa),
    }


@router.get("/mi-empresa", response_model=EmpresaRespuesta)
def mi_empresa(
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    """Devuelve la empresa del usuario autenticado con factory config incluida."""
    return AuthTenancyFacade.obtener_empresa(empresa_id=current_user.empresa_id, db=db)


@router.get("/{empresa_id}", response_model=EmpresaRespuesta)
def obtener_empresa(
    empresa_id: UUID,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_current_user),
):
    return AuthTenancyFacade.obtener_empresa_para_usuario(
        empresa_id=empresa_id,
        current_empresa_id=current_user.empresa_id,
        db=db,
    )
