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
- Herramienta: OpenAI Codex (asistente de programación).
- Tarea: US-D3.T2, adaptadores Slack y Discord, restricciones de destino,
  configuración, pruebas con HTTP simulado y documentación.
- Alcance: adaptadores preparados para composición; no se atribuye a M2 un
  destinatario no presente en su contrato ni se afirma entrega real.

- Fecha: 2026-12-18.
- Herramienta: OpenCode, GPT-6 Luna (asistente de programación).
- Tarea: continuar US-D3.T3, normalizador del comando M2, outbox multicanal,
  dispatcher y pruebas de pipeline siguiendo ANALYZE → PLAN → IMPLEMENT →
  VERIFY → REVIEW → DECIDE.
- Validación: suite completa del servicio, 94 passed y 5 skipped; Ruff `E4,E7,E9,F`,
  compilación Python, `git diff --check` y Compose local pasaron. Los skips cubren
  integraciones sin dependencias/servicios configurados, incluido el smoke test
  opt-in de Mailpit; Docker Desktop no estaba disponible para ejecutarlo ni para
  levantar PostgreSQL/RabbitMQ desechables. Se usa destinatario sintético
  `@localhost.test`, restringido al sink Mailpit local.
- Alcance: implementación desacoplada. El ingestor exige una política de confianza
  inyectada; no se conectó a RabbitMQ, no se configuró esa política ni un resolver
  productivo, no se realizaron envíos y no se afirma integración T4 completa.

- Fecha: 2026-12-18.
- Herramienta: OpenCode, GPT-6 Luna (asistente de programación).
- Tarea: iniciar US-D3.T4 en `feat/US-D3-T4-delivery-tests`, siguiendo
  ANALYZE → PLAN → IMPLEMENT → VERIFY → REVIEW → DECIDE y los criterios del brief
  del harness.
- Alcance: Compose desechable con PostgreSQL/RabbitMQ/Mailpit y pruebas opt-in
  para ACK después de commit, deduplicación, reintento/fallo permanente,
  recuperación tras reinicio simulado y SMTP a Mailpit local. Contratos M2 y
  destinatarios son fixtures, no integración productiva.
- Validación: 94 passed, 8 skipped; Ruff `E4,E7,E9,F`, compilación, `git diff
  --check` y `docker compose -f docker-compose.t4.yml -p pubtube-t4 --profile t4
  config --quiet` pasaron. Las pruebas de servicios desechables no se ejecutaron
  porque Docker Desktop no está disponible.
