# Cambios necesarios en la VPS

**PENDIENTE.** Ninguno de estos cambios fue aplicado. No activar actualizaciones automáticas del Gateway hasta integrar la protección que existe en la imagen activa y verificar el digest y las pruebas. Consultar [discrepancias](09_DISCREPANCIAS_DESPLIEGUE.md).

La propuesta versionada añade red Docker interna `messaging-internal` a RabbitMQ, Gateway, notificaciones y M3, sin puerto público del broker. Añade `EVENTS_SOURCE`, `RABBITMQ_URL`, `RABBITMQ_EXCHANGE`, `RABBITMQ_QUEUE`, `RABBITMQ_ROUTING_KEYS`, `RABBITMQ_PREFETCH_COUNT`, `RABBITMQ_RECONNECT_SECONDS` y `GATEWAY_WUD_WATCH` y `GATEWAY_CORS_ORIGINS`; este último debe contener los orígenes exactos del frontend separados por comas, nunca `*` con credenciales; `EVENTS_SOURCE` permanece mock y WUD del Gateway apagado por defecto. La URL AMQP, con credenciales proporcionadas por el administrador, debe guardarse en el archivo protegido de entorno y nunca registrarse. M3 recibe su configuración `AMQP_URL` y `EVENT_TRANSPORT` mediante su propio archivo de entorno; no activar hasta acordar con M3. El worker de saga es perfil optativo y necesita coordinación con M2.

Notificaciones requiere cola independiente preexistente con retry/DLQ y un adaptador de destinatario autorizado antes de habilitar consumo. No modificar `q.m4.experience` ni asumir que los bindings de M2 satisfacen esa topología. La proyección de dashboard tiene migración explícita pero permanece inactiva: requiere estrategia de reconciliación y verificación de propietario, además de decidir su integración con la base M4. No hay instrucciones para reinicializar bases.

Antes de cualquier cambio: respaldar de forma segura el Compose efectivo y archivos de configuración afectados, sin publicar secretos; registrar imagen y digest anteriores. Validar en infraestructura aislada, coordinar indisponibilidad si la hubiera y aplicar mediante GitHub Actions → GHCR → WUD solo tras revisión. Comprobar SHA OCI, salud, autenticación y flujo de prueba no destructivo. Rollback: restaurar el Compose respaldado y el digest conocido anterior, sin borrar ni reinicializar volúmenes; comprobar salud y aislamiento. No usar `docker compose down -v`.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
