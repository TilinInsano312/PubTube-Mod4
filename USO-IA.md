# Uso de IA

- Fecha: 2026-12-10.
- Herramienta: OpenAI Codex (asistente de programación).
- Tarea: US-D2.T2, inspección de arquitectura y contratos, implementación de un servicio separado con persistencia PostgreSQL, endpoint, migraciones, pruebas y documentación.
- Validación: revisión del código y ejecución de las comprobaciones indicadas en la entrega; las pruebas locales no acreditan integración completa con M3 ni RabbitMQ.
- Responsabilidad: el equipo debe revisar el diff, los contratos intermodulares y los resultados de CI antes de integrar.

- Fecha: 2026-12-17.
- Herramienta: OpenAI Codex (asistente de programación).
- Tarea: US-D3.T1, diseño e implementación de un adaptador SMTP estándar,
  puerto de entrega de notificaciones, resolución autorizada de destinatarios,
  configuración Compose, pruebas específicas y documentación.
- Verificaciones realizadas: revisión humana pendiente del diff, revisión de
  los contratos actuales de M2/M3, pruebas del adaptador con un doble SMTP,
  validación del mensaje MIME y de adjuntos PDF, clasificación de fallos y
  protección de secretos en logs. La integración real con Mailpit, el relay
  gratuito, M2, M3 y el CI debe verificarse por el equipo antes de aceptar el
  PR.
- Responsabilidad: el equipo debe confirmar la fuente autorizada para resolver
  correos por UUID, los límites del proveedor elegido, la configuración de la
  VPS y las garantías de duplicados/reintentos. No se declara integración real
  entre módulos a partir de dobles locales.

- Fecha: 2026-12-18.
- Herramienta: OpenAI Codex.
- Tarea: US-D3.T2, adaptadores Slack y Discord, restricciones de destino,
  configuración, pruebas con HTTP simulado y documentación.
- Alcance: adaptadores preparados para composición; no se atribuye a M2 un
  destinatario no presente en su contrato ni se afirma entrega real.

## US-D9 (2026-12-19)

Se utilizó asistencia de IA para inspeccionar contratos M3/M4, implementar reportes PDF, persistencia, scheduler, Gateway, UI y pruebas. Se verificaron cambios con pytest, Ruff, npm, Docker Compose y PostgreSQL/Mailpit desechables; el informe de limitaciones está en `docs/reports.md`. La revisión humana y los PR siguen pendientes.

- Fecha: 2026-12-20.
- Herramienta: OpenCode, GPT-6 Luna (asistente de programación).
- Tarea: alinear los cambios US-D3.T3/T4 con las versiones de worker, migración
  y persistencia ya integradas en `develop`, retirando la implementación
  duplicada del outbox y su política de retry.
- Cambios: se conservaron las plantillas T3 y se adaptaron las pruebas T4 al
  `NotificationConsumer`, `NotificationRepository` y `DeliveryWorker` existentes.
  Se corrigió la cola temporal para RabbitMQ 4 y la conectividad de loopback
  para Docker Desktop. No se habilitó un resolver productivo M2/M3.
- Validación local con PostgreSQL, RabbitMQ 4 y Mailpit desechables: 66 passed;
  Ruff `E4,E7,E9,F` y configuración de Compose pasaron. El stack temporal se
  retiró al finalizar.
