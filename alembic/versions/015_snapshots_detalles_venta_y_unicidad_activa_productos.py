"""snapshots_detalles_venta_y_unicidad_activa_productos

Revision ID: 015
Revises: 014
Create Date: 2026-11-27

Implements ADR-006 S3-3 schema changes:
1. Adds historical product snapshot columns to detalles_venta without duplicating
   precio_unitario, cantidad, or subtotal:
   - producto_nombre_snapshot VARCHAR(150) NULL
   - producto_codigo_snapshot VARCHAR(100) NULL
   - producto_unidad_snapshot VARCHAR(30) NULL
2. Performs safe historical backfill from productos by producto_id while preserving
   compatibility for legacy rows whose referenced product no longer exists (NULL).
3. Replaces global tenant barcode uniqueness (uq_producto_empresa_barras) on productos
   with a partial unique index for active products only:
   uq_producto_empresa_barras_activo ON productos (empresa_id, codigo_barras)
   WHERE is_active IS TRUE.
"""
from alembic import op
import sqlalchemy as sa

revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None


def _quote_ident(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def upgrade() -> None:
    """Add snapshot columns, backfill safely, and switch barcode uniqueness to active-only."""
    bind = op.get_bind()

    # 1. Add snapshot columns (nullable=True for legacy backfill compatibility)
    op.execute(
        "ALTER TABLE detalles_venta "
        "ADD COLUMN IF NOT EXISTS producto_nombre_snapshot VARCHAR(150)"
    )
    op.execute(
        "ALTER TABLE detalles_venta "
        "ADD COLUMN IF NOT EXISTS producto_codigo_snapshot VARCHAR(100)"
    )
    op.execute(
        "ALTER TABLE detalles_venta "
        "ADD COLUMN IF NOT EXISTS producto_unidad_snapshot VARCHAR(30)"
    )

    # 2. Safe backfill from productos; legacy rows without a matching product stay NULL
    op.execute(
        """
        UPDATE detalles_venta dv
        SET
            producto_nombre_snapshot = COALESCE(dv.producto_nombre_snapshot, p.nombre),
            producto_codigo_snapshot = COALESCE(dv.producto_codigo_snapshot, p.codigo_barras),
            producto_unidad_snapshot = COALESCE(dv.producto_unidad_snapshot, p.unidad_medida::text)
        FROM productos p
        WHERE dv.producto_id = p.id
          AND (
              dv.producto_nombre_snapshot IS NULL
              OR dv.producto_codigo_snapshot IS NULL
              OR dv.producto_unidad_snapshot IS NULL
          )
        """
    )

    # 3. Drop legacy full-table unique constraint on (empresa_id, codigo_barras) defensively
    uq_rows = bind.execute(
        sa.text(
            """
            SELECT c.conname
            FROM pg_constraint c
            WHERE c.contype = 'u'
              AND c.conrelid = CAST('productos' AS regclass)
              AND (
                  SELECT array_agg(a.attname::text ORDER BY a.attname)
                  FROM pg_attribute a
                  WHERE a.attrelid = c.conrelid
                    AND a.attnum = ANY(c.conkey)
              ) = ARRAY['codigo_barras', 'empresa_id']
            """
        )
    ).fetchall()
    for (constraint_name,) in uq_rows:
        op.execute(
            f"ALTER TABLE productos DROP CONSTRAINT IF EXISTS {_quote_ident(constraint_name)}"
        )
    op.execute(
        "ALTER TABLE productos DROP CONSTRAINT IF EXISTS uq_producto_empresa_barras"
    )

    # 4. Create partial unique index for active products per company
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_producto_empresa_barras_activo
        ON productos (empresa_id, codigo_barras)
        WHERE is_active IS TRUE
        """
    )


def downgrade() -> None:
    """Restore full barcode unique constraint safely and drop only the 3 snapshot columns."""
    bind = op.get_bind()

    # Guard against restoring global uniqueness if inactive+active duplicates already exist
    duplicates = bind.execute(
        sa.text(
            """
            SELECT empresa_id::text, codigo_barras, COUNT(*)
            FROM productos
            GROUP BY empresa_id, codigo_barras
            HAVING COUNT(*) > 1
            """
        )
    ).fetchall()
    if duplicates:
        sample = ", ".join(f"({row[0]}, {row[1]}: {row[2]})" for row in duplicates[:5])
        raise RuntimeError(
            "No se puede revertir migración 015: existen códigos de barras duplicados "
            f"entre productos activos e inactivos ({sample}). Reconcilia los duplicados "
            "antes de restaurar uq_producto_empresa_barras."
        )

    op.execute("DROP INDEX IF EXISTS uq_producto_empresa_barras_activo")
    op.create_unique_constraint(
        "uq_producto_empresa_barras",
        "productos",
        ["empresa_id", "codigo_barras"],
    )

    op.execute(
        "ALTER TABLE detalles_venta DROP COLUMN IF EXISTS producto_unidad_snapshot"
    )
    op.execute(
        "ALTER TABLE detalles_venta DROP COLUMN IF EXISTS producto_codigo_snapshot"
    )
    op.execute(
        "ALTER TABLE detalles_venta DROP COLUMN IF EXISTS producto_nombre_snapshot"
    )
