"""Cashier/employee management HTTP routes routed exclusively through AuthTenancyFacade."""
from typing import Any, List
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.auth_tenancy.api import AuthTenancyFacade
from app.database import get_db
from app.dependencies import get_current_user_admin
from app.schemas.usuario import (
    EmpleadoCrear,
    EmpleadoEstadoUpdate,
    EmpleadoRespuesta,
)

router = APIRouter(prefix="/usuarios", tags=["Gestión de Empleados / Cajeros"])


@router.get("/empleados", response_model=List[EmpleadoRespuesta])
def listar_empleados(
    current_user: Any = Depends(get_current_user_admin),
    db: Session = Depends(get_db),
):
    """Lista todos los cajeros/empleados de la empresa del administrador."""
    return AuthTenancyFacade.listar_cajeros(empresa_id=current_user.empresa_id, db=db)


@router.post("/empleados", response_model=EmpleadoRespuesta, status_code=status.HTTP_201_CREATED)
def crear_empleado(
    data: EmpleadoCrear,
    current_user: Any = Depends(get_current_user_admin),
    db: Session = Depends(get_db),
):
    """
    Crea un nuevo cajero. En Plan Básico valida con SELECT FOR UPDATE
    que no se superen los 3 cajeros activos permitidos.
    """
    return AuthTenancyFacade.crear_cajero(
        empresa_id=current_user.empresa_id,
        data=data,
        db=db,
    )


@router.patch("/empleados/{cajero_id}/estado", response_model=EmpleadoRespuesta)
def cambiar_estado_empleado(
    cajero_id: UUID,
    data: EmpleadoEstadoUpdate,
    current_user: Any = Depends(get_current_user_admin),
    db: Session = Depends(get_db),
):
    """
    Activa o desactiva a un cajero. Si es reactivación en Plan Básico,
    valida con SELECT FOR UPDATE que no se exceda el cupo de 3 cajeros activos.
    """
    return AuthTenancyFacade.cambiar_estado_cajero(
        empresa_id=current_user.empresa_id,
        cajero_id=cajero_id,
        nuevo_estado=data.is_active,
        db=db,
    )
