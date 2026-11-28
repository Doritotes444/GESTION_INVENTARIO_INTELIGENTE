"""TDD tests for S4-1: migrating auth, empresas, and usuarios routers to AuthTenancyFacade.

Covers:
- Architectural AST guard: zero app.services imports, zero *.internal imports,
  zero direct ORM queries in auth.py, empresas.py, and usuarios.py.
- Facade public API contracts returning immutable frozen DTOs (no ORM leaks).
- Full HTTP flows:
  * Superadmin company creation (POST /empresas/) and simple registration (POST /registro).
  * Complete registration (POST /auth/registro-completo), login (POST /token), and GET /me.
  * Own company read (GET /empresas/mi-empresa, GET /empresas/{id}) and foreign company rejection (403).
  * Cashier listing, creation, deactivation, reactivation, and Basic plan 3-cashier limit (403).
"""
import ast
import uuid
from dataclasses import FrozenInstanceError, is_dataclass
from pathlib import Path

import pytest

from app import database as db_module
from app import models
from app.auth_tenancy.api import AuthTenancyFacade

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_auth_empresas_usuarios_routers_use_only_public_auth_tenancy_facade():
    """Routers auth, empresas, and usuarios must not import app.services, *.internal, or run ORM queries."""
    target_routers = [
        REPO_ROOT / "app" / "routers" / "auth.py",
        REPO_ROOT / "app" / "routers" / "empresas.py",
        REPO_ROOT / "app" / "routers" / "usuarios.py",
    ]
    forbidden_orm_calls = {"query", "add", "commit", "delete", "flush", "execute"}

    for router_path in target_routers:
        source = router_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(router_path))

        imports_facade = False
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("app.services"), (
                    f"{router_path.name} must not import from {node.module}"
                )
                assert ".internal" not in node.module, (
                    f"{router_path.name} must not import internal module {node.module}"
                )
                if node.module in {"app.auth_tenancy.api", "app.auth_tenancy.api.facade"}:
                    if any(alias.name == "AuthTenancyFacade" for alias in node.names):
                        imports_facade = True
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("app.services"), (
                        f"{router_path.name} must not import {alias.name}"
                    )
                    assert ".internal" not in alias.name, (
                        f"{router_path.name} must not import internal module {alias.name}"
                    )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.value.id == "db":
                    assert node.func.attr not in forbidden_orm_calls, (
                        f"{router_path.name} must not execute direct ORM operation db.{node.func.attr}()"
                    )

        assert imports_facade, (
            f"{router_path.name} must import AuthTenancyFacade from app.auth_tenancy.api"
        )


def test_auth_tenancy_facade_exposes_public_methods_returning_immutable_dtos(client):
    """AuthTenancyFacade must expose public methods returning frozen DTOs rather than ORM entities."""
    expected_methods = (
        "registrar_usuario",
        "registrar_usuario_con_empresa",
        "login_usuario",
        "obtener_perfil_usuario",
        "crear_empresa",
        "obtener_empresa",
        "obtener_empresa_para_usuario",
        "listar_cajeros",
        "crear_cajero",
        "cambiar_estado_cajero",
    )
    for method_name in expected_methods:
        assert hasattr(AuthTenancyFacade, method_name), (
            f"AuthTenancyFacade is missing required public method {method_name}()"
        )

    reg = client.post(
        "/api/v1/auth/registro-completo",
        json={
            "nombre_comercial": "Tienda DTO S41",
            "nit_o_cedula": f"941-{uuid.uuid4().hex[:8]}",
            "email": f"dto_s41_{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
            "rol": "admin",
        },
    )
    assert reg.status_code == 201, reg.text
    empresa_id = uuid.UUID(reg.json()["usuario"]["empresa_id"])
    user_id = uuid.UUID(reg.json()["usuario"]["id"])

    db = db_module.SessionLocal()
    try:
        company_dto = AuthTenancyFacade.obtener_empresa(empresa_id=empresa_id, db=db)
        assert is_dataclass(company_dto)
        assert not isinstance(company_dto, models.Empresa)
        assert company_dto.id == empresa_id
        with pytest.raises(FrozenInstanceError):
            company_dto.nombre_comercial = "Mutado"

        user_dto = AuthTenancyFacade.obtener_perfil_usuario(
            usuario_id=user_id,
            empresa_id=empresa_id,
            db=db,
        )
        assert is_dataclass(user_dto)
        assert not isinstance(user_dto, models.Usuario)
        assert user_dto.id == user_id
        with pytest.raises(FrozenInstanceError):
            user_dto.email = "mutado@example.com"
    finally:
        db.close()


def test_superadmin_create_company_simple_register_login_and_me_flow(client, monkeypatch):
    """Verify superadmin POST /empresas/, POST /registro, POST /token, and GET /me."""
    monkeypatch.setenv("SUPERADMIN_KEY", "s41-superadmin-test-key")

    # Reject missing/invalid superadmin key
    forbidden = client.post(
        "/empresas/",
        json={"nombre_comercial": "No Key", "nit_o_cedula": f"900-{uuid.uuid4().hex[:8]}"},
        headers={"x-superadmin-key": "wrong-key"},
    )
    assert forbidden.status_code == 403

    # Create company as superadmin
    nit = f"901-{uuid.uuid4().hex[:8]}"
    create_emp = client.post(
        "/empresas/",
        json={"nombre_comercial": "Tienda SuperAdmin S41", "nit_o_cedula": nit},
        headers={"x-superadmin-key": "s41-superadmin-test-key"},
    )
    assert create_emp.status_code == 201, create_emp.text
    emp_payload = create_emp.json()
    assert emp_payload["mensaje"] == "Empresa creada exitosamente"
    empresa_id = emp_payload["empresa"]["id"]
    assert emp_payload["empresa"]["plan"] == "basic"
    assert emp_payload["empresa"]["dias_trial_restantes"] is not None

    # Simple registration against that company
    email = f"reg_s41_{uuid.uuid4().hex[:6]}@example.com"
    reg = client.post(
        "/registro",
        json={
            "nombre": "Admin Registro",
            "email": email,
            "password": "Password123!",
            "empresa_id": empresa_id,
            "rol": "admin",
        },
    )
    assert reg.status_code == 201, reg.text
    reg_body = reg.json()
    assert reg_body["token_type"] == "bearer"
    assert reg_body["usuario"]["email"] == email
    assert reg_body["usuario"]["empresa_id"] == empresa_id

    # Login via /token
    login = client.post("/token", json={"email": email, "password": "Password123!"})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    assert token

    # Read profile via /me
    me = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    assert me.json()["email"] == email
    assert me.json()["empresa_id"] == empresa_id


def test_company_read_own_and_reject_foreign_tenant(client):
    """Verify GET /empresas/mi-empresa, GET /empresas/{own} (200), and GET /empresas/{other} (403)."""
    reg_a = client.post(
        "/api/v1/auth/registro-completo",
        json={
            "nombre_comercial": "Empresa A S41",
            "nit_o_cedula": f"910-{uuid.uuid4().hex[:8]}",
            "email": f"emp_a_{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
            "rol": "admin",
        },
    )
    reg_b = client.post(
        "/api/v1/auth/registro-completo",
        json={
            "nombre_comercial": "Empresa B S41",
            "nit_o_cedula": f"920-{uuid.uuid4().hex[:8]}",
            "email": f"emp_b_{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
            "rol": "admin",
        },
    )
    assert reg_a.status_code == 201 and reg_b.status_code == 201

    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    empresa_a_id = reg_a.json()["usuario"]["empresa_id"]
    empresa_b_id = reg_b.json()["usuario"]["empresa_id"]

    mi_emp = client.get("/empresas/mi-empresa", headers=headers_a)
    assert mi_emp.status_code == 200, mi_emp.text
    assert mi_emp.json()["id"] == empresa_a_id
    assert mi_emp.json()["nombre_comercial"] == "Empresa A S41"

    own_emp = client.get(f"/empresas/{empresa_a_id}", headers=headers_a)
    assert own_emp.status_code == 200, own_emp.text
    assert own_emp.json()["id"] == empresa_a_id

    foreign_emp = client.get(f"/empresas/{empresa_b_id}", headers=headers_a)
    assert foreign_emp.status_code == 403
    assert foreign_emp.json()["detail"] == "Acceso no autorizado"


def test_cashiers_crud_state_toggle_and_basic_plan_limit_of_three(client):
    """Verify cashier list/create/deactivate/reactivate and 3-active-cashier Basic plan cap."""
    reg = client.post(
        "/api/v1/auth/registro-completo",
        json={
            "nombre_comercial": "Tienda Cajeros S41",
            "nit_o_cedula": f"930-{uuid.uuid4().hex[:8]}",
            "email": f"admin_caj_{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
            "rol": "admin",
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    # Initially 0 cashiers
    initial_list = client.get("/api/usuarios/empleados", headers=headers)
    assert initial_list.status_code == 200
    assert initial_list.json() == []

    # Create 3 active cashiers (Basic plan max = 3)
    created_ids = []
    for idx in range(1, 4):
        res = client.post(
            "/api/usuarios/empleados",
            json={
                "nombre": f"Cajero {idx}",
                "email": f"cajero{idx}_{uuid.uuid4().hex[:6]}@example.com",
                "password": "Password123!",
            },
            headers=headers,
        )
        assert res.status_code == 201, res.text
        created_ids.append(res.json()["id"])

    # 4th active cashier MUST be blocked with 403
    fourth_blocked = client.post(
        "/api/usuarios/empleados",
        json={
            "nombre": "Cajero 4",
            "email": f"cajero4_{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
        },
        headers=headers,
    )
    assert fourth_blocked.status_code == 403
    assert "3 cajeros activos" in fourth_blocked.json()["detail"]

    # Deactivate cashier 1 -> frees a slot
    deact = client.patch(
        f"/api/usuarios/empleados/{created_ids[0]}/estado",
        json={"is_active": False},
        headers=headers,
    )
    assert deact.status_code == 200, deact.text
    assert deact.json()["is_active"] is False

    # Now creating cashier 4 succeeds (active count = 3 again)
    fourth_ok = client.post(
        "/api/usuarios/empleados",
        json={
            "nombre": "Cajero 4 Permitido",
            "email": f"cajero4ok_{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
        },
        headers=headers,
    )
    assert fourth_ok.status_code == 201, fourth_ok.text
    created_ids.append(fourth_ok.json()["id"])

    # Reactivating cashier 1 while 3 are active MUST fail with 403
    react_blocked = client.patch(
        f"/api/usuarios/empleados/{created_ids[0]}/estado",
        json={"is_active": True},
        headers=headers,
    )
    assert react_blocked.status_code == 403

    # Deactivate cashier 2, then reactivating cashier 1 succeeds
    deact2 = client.patch(
        f"/api/usuarios/empleados/{created_ids[1]}/estado",
        json={"is_active": False},
        headers=headers,
    )
    assert deact2.status_code == 200

    react_ok = client.patch(
        f"/api/usuarios/empleados/{created_ids[0]}/estado",
        json={"is_active": True},
        headers=headers,
    )
    assert react_ok.status_code == 200, react_ok.text
    assert react_ok.json()["is_active"] is True

    # List returns all 4 cashiers
    final_list = client.get("/api/usuarios/empleados", headers=headers)
    assert final_list.status_code == 200
    assert len(final_list.json()) == 4
