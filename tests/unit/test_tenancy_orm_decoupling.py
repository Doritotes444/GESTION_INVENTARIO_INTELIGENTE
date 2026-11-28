"""TDD tests for S3-2 + S3-3 ORM and metadata decoupling (ADR-006).

Verifies:
- Base.metadata conserves exact 3 intra-module physical FKs and 0 cross-module FKs.
- All cross-module ORM relationships are completely removed (0 viewonly=True):
  - Tenancy relationships to/from Empresa (removed in S3-2).
  - Remaining cross-module relationships Usuario <-> Venta, Producto <-> DetalleVenta,
    and SoporteTicket.usuario (removed in S3-3).
- Decoupled empresa_id columns stay NOT NULL indexed UUIDs.
- DetalleVenta defines historical snapshot columns without duplicating precio_unitario,
  cantidad, or subtotal.
- Producto replaces global tenant uniqueness with partial unique index for active rows.
"""
from sqlalchemy import inspect as sa_inspect

from app import models
from app.database import Base


def test_base_metadata_conserves_exact_three_internal_fks_and_zero_tenancy_cross_fks():
    """Base.metadata must keep only the 3 intra-module FKs and 0 cross-module FKs."""
    actual_fks: set[tuple[str, str, str]] = set()
    for table_name, table in Base.metadata.tables.items():
        for fk in table.foreign_keys:
            actual_fks.add((table_name, fk.parent.name, fk.target_fullname))

    expected_internal_fks = {
        ("usuarios", "empresa_id", "empresas.id"),
        ("detalles_venta", "venta_id", "ventas.id"),
        ("soporte_mensajes", "ticket_id", "soporte_tickets.id"),
    }
    forbidden_tenancy_fks = {
        ("productos", "empresa_id", "empresas.id"),
        ("ventas", "empresa_id", "empresas.id"),
        ("soporte_tickets", "empresa_id", "empresas.id"),
        ("agent_commands", "empresa_id", "empresas.id"),
    }

    assert actual_fks.isdisjoint(forbidden_tenancy_fks), (
        f"Cross-module tenancy FKs still present in Base.metadata: "
        f"{actual_fks & forbidden_tenancy_fks}"
    )
    assert actual_fks == expected_internal_fks, (
        f"Expected exact 3 internal FKs {expected_internal_fks}, got {actual_fks}"
    )


def test_all_cross_module_orm_relationships_removed_and_only_internal_remain():
    """Zero cross-module ORM relationships remain after S3-3 (no viewonly=True)."""
    expected_relationships = {
        models.Empresa: {"usuarios"},
        models.Usuario: {"empresa"},
        models.Producto: set(),
        models.Venta: {"detalles"},
        models.DetalleVenta: {"venta"},
        models.SoporteTicket: {"mensajes"},
        models.SoporteMensaje: {"ticket"},
        models.AgentCommand: set(),
    }

    for model_cls, expected_rel_names in expected_relationships.items():
        mapper = sa_inspect(model_cls)
        actual_rel_names = set(mapper.relationships.keys())
        assert actual_rel_names == expected_rel_names, (
            f"{model_cls.__name__} relationships mismatch: "
            f"expected {expected_rel_names}, got {actual_rel_names}"
        )
        for rel in mapper.relationships:
            assert rel.viewonly is False, (
                f"{model_cls.__name__}.{rel.key} must not use viewonly=True"
            )


def test_detalles_venta_defines_snapshot_columns_without_duplicating_prices():
    """DetalleVenta must define the 3 ADR-006 snapshot columns alongside existing price fields."""
    cols = set(models.DetalleVenta.__table__.columns.keys())
    for required_col in (
        "producto_nombre_snapshot",
        "producto_codigo_snapshot",
        "producto_unidad_snapshot",
        "precio_unitario",
        "cantidad",
        "subtotal",
    ):
        assert required_col in cols, f"Missing column {required_col} on detalles_venta"

    # Ensure no duplicated price/subtotal snapshot columns were introduced
    for forbidden_dup in ("precio_unitario_snapshot", "subtotal_snapshot", "cantidad_snapshot"):
        assert forbidden_dup not in cols, f"Duplicated column {forbidden_dup} must not exist"


def test_tenancy_empresa_id_columns_remain_indexed_non_null_uuids():
    """Decoupled empresa_id columns must stay non-null UUIDs covered by tenancy indexes."""
    expected_indexes = {
        "productos": "idx_productos_empresa",
        "ventas": "idx_ventas_empresa_fecha",
        "soporte_tickets": "idx_soporte_tickets_empresa",
        "agent_commands": "idx_agent_commands_empresa",
    }

    for table_name, index_name in expected_indexes.items():
        table = Base.metadata.tables[table_name]
        col = table.c.empresa_id
        assert col.nullable is False, f"{table_name}.empresa_id must remain NOT NULL"
        assert len(col.foreign_keys) == 0, f"{table_name}.empresa_id must have 0 FKs"
        index_names = {idx.name for idx in table.indexes}
        assert index_name in index_names, (
            f"Missing expected tenancy index {index_name} on {table_name}"
        )


def test_producto_uses_partial_unique_index_for_active_barcodes():
    """Producto must replace global uq_producto_empresa_barras with active-only partial index."""
    table = Base.metadata.tables["productos"]
    unique_constraint_names = {c.name for c in table.constraints if getattr(c, "name", None)}
    assert "uq_producto_empresa_barras" not in unique_constraint_names

    partial_idx = next(
        (idx for idx in table.indexes if idx.name == "uq_producto_empresa_barras_activo"),
        None,
    )
    assert partial_idx is not None, "Missing partial unique index uq_producto_empresa_barras_activo"
    assert partial_idx.unique is True
    assert [col.name for col in partial_idx.columns] == ["empresa_id", "codigo_barras"]
