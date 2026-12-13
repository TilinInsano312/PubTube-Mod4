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

- Revisión de PRs y coordinación de integración secuencial a `develop`; PRs #22–#27 abiertos, sin integrar ni desplegar.
- Incorporar al contrato público y probar en DEV solo después de publicar y desplegar las nuevas imágenes.

## Pendientes

- Conectar fuente de identidad y de eventos autorizada; reconciliación histórica; establecer estado de sincronización real del dashboard.
- Push privado del timeline integrado/desplegado y autorización E2E con M1, M2 y M3. El componente durable está implementado y probado con servicios efímeros en PR #27, pendiente de CI/revisión; el contrato de propietario continúa bloqueado externamente.
- Suite E2E de escritura completa en entorno real, pruebas de reinicio del broker y prueba funcional autenticada en DEV. CI #49053517728 del PR #25 ya pasó sus cinco jobs; la secuencia write permanece sin ejecutar por falta de acceso/confirmación segura para M1 y modo simulado M3.
- Verificar CORS con el origen real de frontend y completar OAuth, trazabilidad, OpenAPI y escenarios de frontend.
- Revisar, integrar y desplegar mediante el flujo establecido; verificar digest, revisión y WUD. No se desplegaron estas ramas; los digests activos siguen en SHA `eb2648b2...`, y WUD del Gateway sigue desactivado.
- Habilitar el SSE durable únicamente después de integrar, desplegar, comprobar migración/DB y validar CORS y autorización; el feature flag permanece apagado.

**BLOQUEADO POR DEPENDENCIA EXTERNA:** identidad confiable en eventos M1/M3 (M1 ya publica por outbox en código remoto, pero falta ownerId y verificación de despliegue), publicación identificable/reconciliación histórica de M3 y topología de notificaciones acordada con M2. Los componentes M4 disponibles en PRs deben integrar y verificarse antes de habilitarlos.

## Actualización 2026-12-13 01:58 UTC

El PR #21 se integró en `eb2648b`; los tres servicios M4 continúan con esa revisión y healthchecks saludables. Se revalidó Gateway health/OpenAPI (200) y la protección de dashboard/notificaciones (401 sin JWT). M1 estaba reiniciándose; no hubo escrituras en DEV. Para #22, el run anterior #49053696357 pasó los cinco jobs aplicables; el commit documental actual `6117b2a` activó el run #49053970430, cuyos cuatro jobs visibles estaban pendientes en la consulta. PR #25 #49053517728, #26 #49050445729 y #27 #49052648872 aprobaron sus cinco jobs aplicables; publicación GHCR se omite en PR. No se integraron ni desplegaron PRs #22–#27. La evidencia está en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). E2E de negocio autenticado permanece PENDIENTE.
