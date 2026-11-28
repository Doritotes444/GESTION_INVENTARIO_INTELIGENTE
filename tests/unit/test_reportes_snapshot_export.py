"""Regression tests for historical sale exports after S3-3 ORM decoupling."""
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from openpyxl import load_workbook

from app.routers import reportes


def test_sales_excel_export_uses_name_snapshot_without_producto_relationship(monkeypatch):
    """Export must keep the sold name even when the live product relationship no longer exists."""
    empresa_id = uuid4()
    detail = SimpleNamespace(
        cantidad=Decimal("1.000"),
        precio_unitario=Decimal("6500.00"),
        subtotal=Decimal("6500.00"),
        producto_nombre_snapshot="Café Histórico 250g",
    )
    sale = SimpleNamespace(
        id=uuid4(),
        fecha_venta=datetime(2026, 11, 27, 12, 0),
        detalles=[detail],
        total=Decimal("6500.00"),
    )
    monkeypatch.setattr(reportes, "obtener_ventas_empresa", lambda *_: [sale])

    class CapturedStreamingResponse:
        def __init__(self, content, **_kwargs):
            self.content = content.read()

    monkeypatch.setattr(reportes, "StreamingResponse", CapturedStreamingResponse)

    response = reportes.exportar_ventas_excel(
        empresa_id=empresa_id,
        db=object(),
        current_user=SimpleNamespace(empresa_id=empresa_id),
    )

    workbook = load_workbook(BytesIO(response.content), data_only=True)
    assert workbook.active["C2"].value == "Café Histórico 250g"
