# Sprint 3 cerrado — DAT-03: aislamiento de tenancy mediante UUID y fachadas

**Fecha de cierre:** 2026-11-28  
**Estado:** cerrado. `DAT-03` queda **conforme** para el MVP.

## Alcance completado

| Hito | Resultado |
|---|---|
| S3-1 / S3-1B | ADR-006 aceptado: UUID indexados, 3 FKs internas, snapshots, soft delete y `404` anti-enumeración. |
| S3-2 | Migración reversible `014`: se retiraron las 4 FKs de tenancy entre módulos. |
| S3-3 / S3-3A | Migración reversible `015`, snapshots históricos en ventas, índice único parcial para productos activos y exportación Excel desde snapshot. |
| S3-4 | Escrituras cross-module y JWT validan empresa activa mediante `AuthTenancyFacade.ensure_active_company()`. |
| S3-5 | Contrato final ejecutable de DAT-03 y documentación de límites/datos sincronizada. |

## Criterios de cierre y evidencia

- **Esquema:** exactamente 3 FKs internas (`usuarios.empresa_id`, `detalles_venta.venta_id`, `soporte_mensajes.ticket_id`) y 0 FKs cross-module.
- **Tenancy:** `productos`, `ventas`, `soporte_tickets` y `agent_commands` conservan `empresa_id` UUID, no nulo e indexado; sus escrituras pasan por `AuthTenancyFacade` con `404` uniforme para empresa inexistente o inactiva.
- **Historial:** `detalles_venta` conserva `producto_nombre_snapshot`, `producto_codigo_snapshot` y `producto_unidad_snapshot`; el historial y Excel no dependen de una relación viva con `Producto`.
- **PostgreSQL local:** contrato DAT-03 y migraciones `014`/`015` → **10 passed**; ciclo explícito `015 → 014 → 015` terminado en `015 (head)`.
- **CI final:** [Run #46163019795](https://github.com/Tomasberserk/GESTION_INVENTARIO_INTELIGENTE/actions/runs/46163019795) sobre `0e419ec` → **success**. Backend: **119 passed, 0 failed, 0 skipped, 13 warnings** en 47.59 s; cobertura global **82.39%** (`>=80%`) y `app/pos_ventas/*` **100%** (`>=90%`); artefacto `backend-coverage-xml` ID `15269753448` (9,076 bytes). Migraciones, E2E, build frontend, pruebas móviles y Lighthouse también verdes.
- **Controles:** Ruff e import-linter (`7 kept, 0 broken`) verdes; documentación de `02-domain/` y `06-data/` alineada a revisiones `014`/`015`.

## Commits principales

- `1400acc` — ADR-006 aceptado.
- `932eac0` / `6a2f3b8` — migración 014 y evidencia.
- `6de158b` — migración 015, snapshots y exportación histórica.
- `7718df7` — validación de empresa activa mediante fachada.
- `0e419ec` — contrato final de aislamiento y documentación sincronizada.

> La IA asistió en análisis, implementación, pruebas y documentación; las decisiones y validación final corresponden al equipo humano.
