# Estado general M4 — avance parcial

**PENDIENTE: el saneamiento integral y la Sprint Review no están terminados.** La fotografía de DEV y las referencias constan en [diagnóstico](00_DIAGNOSTICO_INICIAL_VPS.md); las dependencias se detallan en [solicitudes a otros módulos](03_DEPENDENCIAS_OTROS_MODULOS.md).

| Prioridad | Hallazgo | Estado |
|---|---|---|
| P0 | Gateway no comparte red con RabbitMQ y cola M4 sin consumidores | VERIFICADO EN DEV |
| P0 | SSE sin filtro por propietario en código | VERIFICADO LOCALMENTE por inspección; no se probó exposición con datos reales |
| P0 | Eventos M1 en proceso, eventos M3 sin dueño/publicación | BLOQUEADO POR DEPENDENCIA EXTERNA |
| P0 | Dashboard sin fuente configurada en arranque del servicio independiente | VERIFICADO LOCALMENTE por inspección; comportamiento desplegado autenticado no probado |
| P0 | Servicio de notificaciones no tiene consumidor productivo que persista eventos | VERIFICADO LOCALMENTE por inspección |
| P1 | Rutas de M1 para listo y thumbnail incorporadas al gateway | IMPLEMENTADO SIN VERIFICACIÓN EN DEV |
| P1 | El código del Gateway y M3 desplegados no tiene revisión verificable por etiqueta | VERIFICADO EN DEV |

Las rutas incorporadas se basan en controladores de M1 develop. Las pruebas de proxy con dobles no constituyen integración real. El worktree original contiene cambios previos que no se incorporaron ni descartaron. No se cambió configuración activa, no se hizo despliegue y no se ha demostrado flujo E2E. La integración con frontend y la demostración completa siguen pendientes; no activar SSE con eventos privados sin autorización por propietario.

## Seguimiento del saneamiento — segunda iteración

- **VERIFICADO LOCALMENTE:** protección fail-closed de timeline y SSE; política de propiedad intercambiable sin implementación predeterminada. Historial no se expone sin autorización confiable. Tokens de servicio no se tratan como usuarios.
- **VERIFICADO EN INTEGRACIÓN:** operaciones de notificaciones y proyección PostgreSQL mediante base desechable; pruebas con dos identidades, idempotencia y orden de eventos. Se emplean contratos y resolutores de prueba, no eventos M3 reales.
- **IMPLEMENTADO SIN VERIFICACIÓN EN DEV:** consumidor opcional de notificaciones, con adaptador de destinatario obligatorio y cola independiente preexistente; proyección de dashboard desactivada. No se ha desplegado ninguna de estas modificaciones.
- **IMPLEMENTADO SIN VERIFICACIÓN EN DEV:** red privada en Compose, saga worker opcional, nuevas variables y etiquetas OCI de revisión; WUD Gateway desactivado por defecto. Requieren revisión y despliegue controlado.
- **PENDIENTE:** fuente y reconciliación autorizada del dashboard, autorización productiva de eventos, mensajería completa y push privado, pruebas E2E de escritura, validación CORS con el frontend real y despliegue. Los componentes internos faltantes no deben atribuirse íntegramente a otros equipos.

La matriz de UI y el catálogo frontend identifican contratos de trabajo y limitaciones; no constituyen prueba de integración real. La herramienta E2E implementa solo smoke de lectura y documenta explícitamente los escenarios pendientes. La recuperación del proxy autenticado del dashboard incorpora cambios preexistentes del checkout original, sin modificar dicho checkout.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
