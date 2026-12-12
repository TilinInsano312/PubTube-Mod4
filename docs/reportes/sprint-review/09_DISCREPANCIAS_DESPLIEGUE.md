# Discrepancias entre Git y despliegue DEV

Fecha: 2026-12-12. Fotografías y SHA de referencia en [diagnóstico inicial](00_DIAGNOSTICO_INICIAL_VPS.md). Se leyó código de la imagen activa mediante `docker cp` exclusivamente de `/app/app`, sin extraer variables o secretos. No se modificó el contenedor.

| Origen | Evidencia | Consecuencia |
|---|---|---|
| `origin/develop` `5d0a6c1` | Dashboard separado; el Gateway de ese commit permite acceso público a dashboard. | No equivale al código efectivamente ejecutado. |
| Checkout original `c1a4da3` | Cambios sin confirmar en seguridad del dashboard, pruebas y documentación. | Se conservaron; no descartarlos ni incluirlos automáticamente. |
| Imagen activa `pubtube-gateway:dashboard-private` | La comparación recursiva de `/app/app` con `gateway/app` del checkout original no mostró diferencias (excluyendo `__pycache__`). No tiene etiqueta OCI de revisión. | La imagen contiene el cambio local del proxy autenticado; no se puede vincular a un commit. |
| Dashboard de la imagen | `api/routes/dashboard.py` reenvía a un dashboard independiente; no implementa agregación. No se observó un contenedor dashboard-api y no resuelve `dashboard-api` desde Gateway. | No hay evidencia de una agregación funcional oculta que se pueda recuperar; el proxy preserva autenticación pero la fuente está ausente. |
| `/opt/pubtube-mod4/docker-compose.prod.yml` | Servicio Gateway usa imagen local y `wud.watch=false`; no es checkout Git. | Cambiar a GHCR sin integrar el control de acceso del checkout original puede reabrir el dashboard. |
| Worktree de revisión | Basado en `origin/develop`, PR #21 contiene rutas y diagnóstico; cambios adicionales aún requieren revisión. | No asumir que el PR #21 o el worktree representan el estado desplegado. |

## Reproducibilidad y actualización

La publicación GHCR de CI añade `org.opencontainers.image.revision` con el SHA de Git para las próximas imágenes; las imágenes ya publicadas no adquieren la etiqueta retroactivamente. El Compose versionado mantiene vigilancia de Gateway desactivada por defecto mediante `GATEWAY_WUD_WATCH=false`. La red interna de mensajería está preparada en Git, pero no debe aplicarse ni habilitar consumidores mientras no se verifiquen contratos, privacidad y compatibilidad de colas. El consumidor del Gateway usa memoria y su ACK no prueba persistencia.

Para adoptar una revisión: acordar e integrar primero la protección autenticada preexistente sin sobrescribir el trabajo del checkout original; verificar CI, GHCR y digest, probar el despliegue aislado, respaldar de forma segura Compose/env/secrets existentes sin publicarlos y documentar el digest y configuración anterior. Actualizar únicamente por el flujo establecido tras revisión. Verificar `docker inspect` de la etiqueta de revisión y digest, health y pruebas autenticadas autorizadas. Antes de activar WUD, comprobar que la versión publicada reproduce la protección y la configuración efectiva de la VPS. Rollback: restaurar el Compose respaldado y el digest anterior de manera controlada, preservando volúmenes; verificar health y acceso. No ejecutar `down -v` ni eliminar datos. Esta es una estrategia propuesta, no una operación efectuada.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
