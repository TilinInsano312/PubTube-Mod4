# Seguimiento de tareas

## Completadas en la rama de trabajo

- Comparación del Gateway activo con el checkout original y registro de diferencias.
- Protección fail-closed de SSE e historial con pruebas de aislamiento.
- Operaciones de lectura, paginación y marcado de notificaciones por usuario.
- Repositorio de proyección de dashboard y migración, inactivos por defecto.
- Configuración propuesta de mensajería, revisión OCI, WUD optativo y CORS configurable con orígenes explícitos.
- Canal SSE durable de notificaciones preparado en PR #26, con cursor PostgreSQL por destinatario y activación opt-in.
- Inventario Trello y matriz UI en lectura; documentación de seguridad y smoke E2E.

## En progreso

- Revisión de PRs y coordinación de integración secuencial a `develop`.
- Incorporar al contrato público y probar en DEV solo después de publicar y desplegar las nuevas imágenes.

## Pendientes

- Conectar fuente de identidad y de eventos autorizada; reconciliación histórica; establecer estado de sincronización real del dashboard.
- Push privado del timeline de eventos y recuperación E2E con M1, M2 y M3. El stream durable de notificaciones está preparado en PR #26, pero aún no está integrado ni activado en DEV.
- Suite E2E de escritura completa, pruebas de reinicio del broker y prueba funcional autenticada en DEV.
- Verificar CORS con el origen real de frontend y completar OAuth, trazabilidad, OpenAPI y escenarios de frontend.
- Revisar, integrar y desplegar mediante el flujo establecido; verificar digest, revisión y WUD.
- Habilitar el SSE durable únicamente después de integrar, desplegar, comprobar migración/DB y validar CORS y autorización; el feature flag permanece apagado.

**BLOQUEADO POR DEPENDENCIA EXTERNA:** identidad confiable y publicación identificable en eventos M3; eventos RabbitMQ de M1; contrato y topología de notificación acordados con M2. La implementación M4 del dashboard, stream de notificaciones, suite aislada y validación DEV está disponible en PRs con CI aprobada, pero falta revisión/integración y su comprobación en ejecución.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
