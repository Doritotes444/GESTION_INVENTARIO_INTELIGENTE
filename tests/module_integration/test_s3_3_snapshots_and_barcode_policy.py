"""Integration tests for S3-3: DetalleVenta snapshots, snapshot serialization, and barcode policy."""
from decimal import Decimal
import inspect
import uuid

from app import database as db_module
from app import models
from app.schemas.venta import DetalleVentaRespuesta
from app.services import venta_service


def _register_admin(client, suffix: str) -> tuple[dict[str, str], str]:
    resp = client.post(
        "/auth/registro-completo",
        json={
            "nombre_comercial": f"Tienda S33 {suffix}",
            "nit_o_cedula": f"901-{uuid.uuid4().hex[:8]}",
            "email": f"admin_s33_{suffix}_{uuid.uuid4().hex[:6]}@example.com",
            "password": "Password123!",
            "rol": "admin",
        },
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    headers = {"Authorization": f"Bearer {payload['access_token']}"}
    return headers, payload["usuario"]["empresa_id"]


def test_venta_persists_product_snapshots_and_survives_rename_and_deactivation(client):
    """A sale must persist product snapshots and keep original values after rename or soft-delete."""
    headers, empresa_id = _register_admin(client, "snap")

    prod_resp = client.post(
        "/api/productos",
        json={
            "nombre": "Arroz Diana 500g",
            "codigo_barras": "7701112223334",
            "precio_costo": 2200.0,
            "precio_venta": 3200.0,
            "cantidad_actual": 20.0,
            "unidad_medida": "kilo",
        },
        headers=headers,
    )
    assert prod_resp.status_code == 201, prod_resp.text
    producto_id = prod_resp.json()["id"]

    sale_resp = client.post(
        f"/api/ventas/{empresa_id}",
        json={"detalles": [{"producto_id": producto_id, "cantidad": 2.0}]},
        headers=headers,
    )
    assert sale_resp.status_code == 201, sale_resp.text
    venta_id = uuid.UUID(sale_resp.json()["venta_id"])

    # Verify snapshot columns persisted directly on detalles_venta
    db = db_module.SessionLocal()
    try:
        detalle = (
            db.query(models.DetalleVenta)
            .filter(models.DetalleVenta.venta_id == venta_id)
            .one()
        )
        assert detalle.producto_nombre_snapshot == "Arroz Diana 500g"
        assert detalle.producto_codigo_snapshot == "7701112223334"
        assert detalle.producto_unidad_snapshot == "kilo"
        assert detalle.precio_unitario == Decimal("3200.00")
    finally:
        db.close()

    # Rename product and change price, then deactivate (soft delete)
    upd = client.put(
        f"/api/productos/{producto_id}",
        json={"nombre": "Arroz Renombrado", "precio_venta": 4900.0},
        headers=headers,
    )
    assert upd.status_code == 200, upd.text

    delete_resp = client.delete(f"/api/productos/{producto_id}", headers=headers)
    assert delete_resp.status_code == 200, delete_resp.text

    # Sales history endpoints must return the historical snapshot, not the mutated/deleted product
    hist_resp = client.get(f"/api/ventas/{empresa_id}", headers=headers)
    assert hist_resp.status_code == 200, hist_resp.text
    hist_ventas = hist_resp.json()
    assert len(hist_ventas) == 1
    hist_detalle = hist_ventas[0]["detalles"][0]
    assert hist_detalle["producto_nombre"] == "Arroz Diana 500g"
    assert hist_detalle["producto_nombre_snapshot"] == "Arroz Diana 500g"
    assert hist_detalle["producto_codigo_snapshot"] == "7701112223334"
    assert hist_detalle["producto_unidad_snapshot"] == "kilo"
    assert hist_detalle["precio_unitario"] == 3200.0

    act_resp = client.get("/api/ventas/actividad", headers=headers)
    assert act_resp.status_code == 200, act_resp.text
    act_detalle = act_resp.json()[0]["detalles"][0]
    assert act_detalle["producto_nombre"] == "Arroz Diana 500g"
    assert act_detalle["producto_codigo_snapshot"] == "7701112223334"
    assert act_detalle["producto_unidad_snapshot"] == "kilo"


def test_sales_queries_and_schema_use_snapshots_without_joinedload_producto():
    """venta_service must not joinedload DetalleVenta.producto; schema handles legacy null rows."""
    service_source = inspect.getsource(venta_service)
    assert "DetalleVenta.producto" not in service_source

    # Legacy DetalleVenta row where snapshot columns are NULL and no .producto relationship exists
    legacy_detail = models.DetalleVenta(
        id=uuid.uuid4(),
        venta_id=uuid.uuid4(),
        producto_id=uuid.uuid4(),
        cantidad=Decimal("1.000"),
        precio_unitario=Decimal("1500.00"),
        subtotal=Decimal("1500.00"),
        producto_nombre_snapshot=None,
        producto_codigo_snapshot=None,
        producto_unidad_snapshot=None,
    )
    assert not hasattr(legacy_detail, "producto")
    serialized = DetalleVentaRespuesta.model_validate(legacy_detail)
    assert serialized.producto_nombre == ""
    assert serialized.producto_nombre_snapshot is None
    assert serialized.producto_codigo_snapshot is None
    assert serialized.producto_unidad_snapshot is None


def test_deactivated_product_barcode_reuse_creates_new_uuid_and_active_duplicate_returns_409(client):
    """Reusing barcode after soft-delete creates a new UUID; two active duplicates return 409."""
    headers, empresa_id = _register_admin(client, "barcode")
    barcode = "7709998887771"

    prod_a_resp = client.post(
        "/api/productos",
        json={
            "nombre": "Leche Original 1L",
            "codigo_barras": barcode,
            "precio_costo": 2500.0,
            "precio_venta": 3800.0,
            "cantidad_actual": 10.0,
            "unidad_medida": "litro",
        },
        headers=headers,
    )
    assert prod_a_resp.status_code == 201, prod_a_resp.text
    id_a = prod_a_resp.json()["id"]

    # Second ACTIVE product with same barcode and company MUST return 409
    dup_active = client.post(
        "/api/productos",
        json={
            "nombre": "Leche Duplicada Activa",
            "codigo_barras": barcode,
            "precio_costo": 2600.0,
            "precio_venta": 3900.0,
            "cantidad_actual": 5.0,
            "unidad_medida": "litro",
        },
        headers=headers,
    )
    assert dup_active.status_code == 409, dup_active.text

    # Record a sale against product A before deactivating it
    sale = client.post(
        f"/api/ventas/{empresa_id}",
        json={"detalles": [{"producto_id": id_a, "cantidad": 1.0}]},
        headers=headers,
    )
    assert sale.status_code == 201, sale.text

    # Soft-delete product A
    del_a = client.delete(f"/api/productos/{id_a}", headers=headers)
    assert del_a.status_code == 200, del_a.text

    # Create product B with the SAME barcode -> MUST succeed with a NEW UUID
    prod_b_resp = client.post(
        "/api/productos",
        json={
            "nombre": "Leche Nueva Presentacion 1L",
            "codigo_barras": barcode,
            "precio_costo": 2900.0,
            "precio_venta": 4200.0,
            "cantidad_actual": 15.0,
            "unidad_medida": "litro",
        },
        headers=headers,
    )
    assert prod_b_resp.status_code == 201, prod_b_resp.text
    id_b = prod_b_resp.json()["id"]
    assert id_b != id_a, "Creating a product with a deactivated barcode must allocate a new UUID"

    # Product A must remain inactive and unmodified in DB
    db = db_module.SessionLocal()
    try:
        prod_a_db = db.query(models.Producto).filter(models.Producto.id == uuid.UUID(id_a)).one()
        prod_b_db = db.query(models.Producto).filter(models.Producto.id == uuid.UUID(id_b)).one()
        assert prod_a_db.is_active is False
        assert prod_a_db.nombre == "Leche Original 1L"
        assert prod_a_db.precio_venta == Decimal("3800.00")
        assert prod_b_db.is_active is True
        assert prod_b_db.nombre == "Leche Nueva Presentacion 1L"
    finally:
        db.close()

    # Another ACTIVE product with same barcode while B is active MUST return 409
    dup_after = client.post(
        "/api/productos",
        json={
            "nombre": "Leche Tercera",
            "codigo_barras": barcode,
            "precio_costo": 3000.0,
            "precio_venta": 4300.0,
            "cantidad_actual": 5.0,
            "unidad_medida": "litro",
        },
        headers=headers,
    )
    assert dup_after.status_code == 409, dup_after.text
