from datetime import datetime
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


class DetalleVentaCrear(BaseModel):
    producto_id: UUID
    cantidad: Decimal

    @field_validator("cantidad")
    @classmethod
    def cantidad_positiva(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("La cantidad debe ser mayor a 0")
        return v


class VentaCrear(BaseModel):
    detalles: List[DetalleVentaCrear]

    @field_validator("detalles")
    @classmethod
    def carrito_no_vacio(cls, v: List[DetalleVentaCrear]) -> List[DetalleVentaCrear]:
        if not v:
            raise ValueError("El carrito no puede estar vacío")
        return v


class DetalleVentaRespuesta(BaseModel):
    """
    Serializa cada línea de venta exclusivamente desde columnas snapshot de
    DetalleVenta (ADR-006 / Migración 015), sin joinedload ni lectura viva de Producto.
    Mantiene compatibilidad con filas legadas cuyos snapshots sean NULL.
    """
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    producto_id: UUID
    cantidad: float
    precio_unitario: float
    subtotal: float
    producto_nombre: str
    producto_nombre_snapshot: Optional[str] = None
    producto_codigo_snapshot: Optional[str] = None
    producto_unidad_snapshot: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _extraer_producto_nombre(cls, data):
        # Si viene directo del ORM (no es dict), lee exclusivamente campos snapshot
        if not isinstance(data, dict):
            nombre_snapshot = getattr(data, "producto_nombre_snapshot", None)
            return {
                "id": data.id,
                "producto_id": data.producto_id,
                "cantidad": data.cantidad,
                "precio_unitario": float(data.precio_unitario),
                "subtotal": float(data.subtotal),
                "producto_nombre": nombre_snapshot or "",
                "producto_nombre_snapshot": nombre_snapshot,
                "producto_codigo_snapshot": getattr(data, "producto_codigo_snapshot", None),
                "producto_unidad_snapshot": getattr(data, "producto_unidad_snapshot", None),
            }
        if "producto_nombre" not in data:
            data = dict(data)
            data["producto_nombre"] = data.get("producto_nombre_snapshot") or ""
        return data


class VentaRespuesta(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    empresa_id: UUID
    fecha_venta: datetime
    total: float
    usuario_id: Optional[UUID] = None
    vendedor_nombre_snapshot: Optional[str] = None
    detalles: List[DetalleVentaRespuesta]


class VentaResumen(BaseModel):
    """Respuesta inmediata después de registrar una venta."""
    mensaje: str
    total: float
    venta_id: UUID
