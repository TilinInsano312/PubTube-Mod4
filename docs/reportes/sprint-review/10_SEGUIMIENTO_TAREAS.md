# Seguimiento de tareas

## Completadas en la rama de trabajo

- Comparación del Gateway activo con el checkout original y registro de diferencias.
- Protección fail-closed de SSE e historial con pruebas de aislamiento.
- Operaciones de lectura, paginación y marcado de notificaciones por usuario.
- Repositorio de proyección de dashboard y migración, inactivos por defecto.
- Configuración propuesta de mensajería, revisión OCI, WUD optativo y CORS configurable con orígenes explícitos.
- Canal SSE durable de notificaciones preparado en PR #26, con cursor PostgreSQL por destinatario y activación opt-in.
- Timeline de eventos con proyección PostgreSQL, cursor por propietario, persistencia antes de ACK y pruebas RabbitMQ/PostgreSQL desechables en PR #27; propietario contractual apagado por defecto.
- Inventario Trello y matriz UI en lectura; documentación de seguridad y smoke E2E.

## En progreso

- Revisión de PRs y coordinación de integración secuencial a `develop`; CI del PR #27 tras corregir compatibilidad RabbitMQ 4 aún en ejecución.
- Incorporar al contrato público y probar en DEV solo después de publicar y desplegar las nuevas imágenes.

## Pendientes

- Conectar fuente de identidad y de eventos autorizada; reconciliación histórica; establecer estado de sincronización real del dashboard.
- Push privado del timeline integrado/desplegado y autorización E2E con M1, M2 y M3. El componente durable está implementado y probado con servicios efímeros en PR #27, pendiente de CI/revisión; el contrato de propietario continúa bloqueado externamente.
- Suite E2E de escritura completa, pruebas de reinicio del broker y prueba funcional autenticada en DEV.
- Verificar CORS con el origen real de frontend y completar OAuth, trazabilidad, OpenAPI y escenarios de frontend.
- Revisar, integrar y desplegar mediante el flujo establecido; verificar digest, revisión y WUD.
- Habilitar el SSE durable únicamente después de integrar, desplegar, comprobar migración/DB y validar CORS y autorización; el feature flag permanece apagado.

**BLOQUEADO POR DEPENDENCIA EXTERNA:** identidad confiable en eventos M1/M3 (M1 ya publica por outbox en código remoto, pero falta ownerId y verificación de despliegue), publicación identificable/reconciliación histórica de M3 y topología de notificaciones acordada con M2. Los componentes M4 disponibles en PRs deben integrar y verificarse antes de habilitarlos.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
