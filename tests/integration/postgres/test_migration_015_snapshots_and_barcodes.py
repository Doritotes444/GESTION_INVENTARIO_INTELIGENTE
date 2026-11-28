"""PostgreSQL integration tests for Migration 015 (ADR-006 / S3-3).

Verifies on a real PostgreSQL instance:
1. Pre-015 `detalles_venta` rows are safely backfilled from `productos` on `upgrade 015`,
   while legacy rows without a matching product remain compatible (`NULL` snapshots).
2. `uq_producto_empresa_barras` is replaced by partial unique index
   `uq_producto_empresa_barras_activo` (`WHERE is_active IS TRUE`):
   - Allows an inactive product and an active product with the same `(empresa_id, codigo_barras)`.
   - Blocks two active products with the same `(empresa_id, codigo_barras)` at DB level.
3. `downgrade 014` removes only the 3 new snapshot columns (preserving `precio_unitario`,
   `cantidad`, `subtotal`) and restores `uq_producto_empresa_barras` when no duplicates exist.
4. `upgrade head` returns cleanly to revision `015`.
"""
import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

REPO_ROOT = Path(__file__).resolve().parents[3]
POSTGRES_URL = (
    os.getenv("TEST_POSTGRES_URL")
    or os.getenv("POSTGRES_URL")
    or "postgresql://postgres:postgres@localhost:5432/gestion_neiva_test"
)


def _check_postgres_alive() -> bool:
    try:
        import psycopg2

        conn = psycopg2.connect(POSTGRES_URL, connect_timeout=3)
        conn.close()
        return True
    except Exception:
        return False


PG_ALIVE = _check_postgres_alive()

pytestmark = pytest.mark.skipif(
    not PG_ALIVE,
    reason=(
        f"PostgreSQL no está disponible en {POSTGRES_URL}. "
        "Configure TEST_POSTGRES_URL o inicie el servicio."
    ),
)


def _run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DATABASE_URL"] = POSTGRES_URL
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_migration_015_backfill_partial_unique_index_and_rollback():
    """Full PostgreSQL verification of migration 015 upgrade, backfill, partial index, and rollback."""
    engine = create_engine(POSTGRES_URL)
    empresa_id = uuid.uuid4()
    prod_id = uuid.uuid4()
    prod_new_active_id = uuid.uuid4()
    prod_dup_active_id = uuid.uuid4()
    venta_id = uuid.uuid4()
    detalle_with_prod_id = uuid.uuid4()
    detalle_legacy_orphan_id = uuid.uuid4()
    missing_prod_id = uuid.uuid4()
    barcode = f"770M015{uuid.uuid4().hex[:8]}"

    try:
        # 0. Force baseline revision 014 so we test real upgrade 014 -> 015 with pre-existing rows
        base = _run_alembic("downgrade", "014")
        assert base.returncode == 0, f"alembic downgrade 014 failed:\n{base.stdout}\n{base.stderr}"

        # Seed pre-015 company, product, sale, detail with product, and legacy detail without product
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO empresas (id, nombre_comercial, nit_o_cedula, plan, is_active)
                    VALUES (:id, 'Tienda M015 PG', :nit, 'basic', true)
                    """
                ),
                {"id": str(empresa_id), "nit": f"NIT-M015-{empresa_id.hex[:8]}"},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO productos
                        (id, empresa_id, codigo_barras, nombre, precio_costo, precio_venta,
                         cantidad_actual, unidad_medida, is_active)
                    VALUES
                        (:id, :emp, :bc, 'Cafe Huila 250g', 5000.00, 7500.00, 12.000, 'gramo', false)
                    """
                ),
                {"id": str(prod_id), "emp": str(empresa_id), "bc": barcode},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO ventas (id, empresa_id, total, is_active)
                    VALUES (:id, :emp, 15000.00, true)
                    """
                ),
                {"id": str(venta_id), "emp": str(empresa_id)},
            )
            conn.execute(
                text(
                    """
                    INSERT INTO detalles_venta
                        (id, venta_id, producto_id, cantidad, precio_unitario, subtotal, is_active)
                    VALUES
                        (:d1, :v, :p1, 1.000, 7500.00, 7500.00, true),
                        (:d2, :v, :p_missing, 1.000, 7500.00, 7500.00, true)
                    """
                ),
                {
                    "d1": str(detalle_with_prod_id),
                    "d2": str(detalle_legacy_orphan_id),
                    "v": str(venta_id),
                    "p1": str(prod_id),
                    "p_missing": str(missing_prod_id),
                },
            )

        # 1. Upgrade to 015
        up = _run_alembic("upgrade", "015")
        assert up.returncode == 0, f"alembic upgrade 015 failed:\n{up.stdout}\n{up.stderr}"

        # Verify backfill populated matched detail and kept orphan legacy detail compatible
        with engine.connect() as conn:
            row_matched = conn.execute(
                text(
                    """
                    SELECT producto_nombre_snapshot, producto_codigo_snapshot, producto_unidad_snapshot
                    FROM detalles_venta WHERE id = :id
                    """
                ),
                {"id": str(detalle_with_prod_id)},
            ).one()
            assert row_matched == ("Cafe Huila 250g", barcode, "gramo")

            row_legacy = conn.execute(
                text(
                    """
                    SELECT producto_nombre_snapshot, producto_codigo_snapshot, producto_unidad_snapshot
                    FROM detalles_venta WHERE id = :id
                    """
                ),
                {"id": str(detalle_legacy_orphan_id)},
            ).one()
            assert row_legacy == (None, None, None)

            # Verify partial unique index exists and old unique constraint is gone
            idx_def = conn.execute(
                text(
                    """
                    SELECT indexdef FROM pg_indexes
                    WHERE schemaname = 'public'
                      AND tablename = 'productos'
                      AND indexname = 'uq_producto_empresa_barras_activo'
                    """
                )
            ).scalar_one_or_none()
            assert idx_def is not None, "Missing partial index uq_producto_empresa_barras_activo"
            assert "UNIQUE INDEX" in idx_def.upper()
            assert "is_active" in idx_def.lower()

            old_uq = conn.execute(
                text(
                    """
                    SELECT conname FROM pg_constraint
                    WHERE conrelid = 'productos'::regclass
                      AND conname = 'uq_producto_empresa_barras'
                    """
                )
            ).scalar_one_or_none()
            assert old_uq is None, "Legacy constraint uq_producto_empresa_barras must be removed"

        # 2. Verify partial unique index behavior at PostgreSQL kernel level:
        # Inactive product + active product with same barcode MUST succeed
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO productos
                        (id, empresa_id, codigo_barras, nombre, precio_costo, precio_venta,
                         cantidad_actual, unidad_medida, is_active)
                    VALUES
                        (:id, :emp, :bc, 'Cafe Nuevo Activo', 5500.00, 8200.00, 10.000, 'gramo', true)
                    """
                ),
                {"id": str(prod_new_active_id), "emp": str(empresa_id), "bc": barcode},
            )

        # Second ACTIVE product with same (empresa_id, codigo_barras) MUST fail with IntegrityError
        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO productos
                            (id, empresa_id, codigo_barras, nombre, precio_costo, precio_venta,
                             cantidad_actual, unidad_medida, is_active)
                        VALUES
                            (:id, :emp, :bc, 'Cafe Duplicado Activo', 5500.00, 8200.00, 5.000, 'gramo', true)
                        """
                    ),
                    {"id": str(prod_dup_active_id), "emp": str(empresa_id), "bc": barcode},
                )

        # Clean up temporary duplicate row so downgrade 014 can restore uq_producto_empresa_barras
        with engine.begin() as conn:
            conn.execute(
                text("DELETE FROM productos WHERE id = :id"),
                {"id": str(prod_new_active_id)},
            )

        # 3. Downgrade 015 -> 014
        down = _run_alembic("downgrade", "014")
        assert down.returncode == 0, f"alembic downgrade 014 failed:\n{down.stdout}\n{down.stderr}"

        with engine.connect() as conn:
            cols_014 = {
                r[0]
                for r in conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = 'detalles_venta'
                        """
                    )
                ).fetchall()
            }
            assert "producto_nombre_snapshot" not in cols_014
            assert "producto_codigo_snapshot" not in cols_014
            assert "producto_unidad_snapshot" not in cols_014
            assert {"precio_unitario", "cantidad", "subtotal"}.issubset(cols_014)

            restored_uq = conn.execute(
                text(
                    """
                    SELECT conname FROM pg_constraint
                    WHERE conrelid = 'productos'::regclass
                      AND conname = 'uq_producto_empresa_barras'
                    """
                )
            ).scalar_one_or_none()
            assert restored_uq == "uq_producto_empresa_barras"

        # 4. Re-upgrade to head (015)
        reup = _run_alembic("upgrade", "head")
        assert reup.returncode == 0, f"alembic upgrade head failed:\n{reup.stdout}\n{reup.stderr}"
    finally:
        # Clean up all temporary test entities and ensure DB returns to head (015)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM detalles_venta WHERE venta_id = :v"), {"v": str(venta_id)})
            conn.execute(text("DELETE FROM ventas WHERE id = :v"), {"v": str(venta_id)})
            conn.execute(
                text("DELETE FROM productos WHERE id IN (:p1, :p2, :p3)"),
                {
                    "p1": str(prod_id),
                    "p2": str(prod_new_active_id),
                    "p3": str(prod_dup_active_id),
                },
            )
            conn.execute(text("DELETE FROM empresas WHERE id = :e"), {"e": str(empresa_id)})
        _run_alembic("upgrade", "head")
        engine.dispose()
