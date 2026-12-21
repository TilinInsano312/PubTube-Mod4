# Activar los eventos reales en la VPS (timeline, notificaciones y saga)

Esta guía conecta M4 a RabbitMQ en producción. Sin ella, el timeline usa
eventos simulados (`EVENTS_SOURCE=mock`) y no se crea ninguna notificación.

## Qué consume y publica M4

| Servicio | Cola (la crea M2) | Eventos | Publica |
| --- | --- | --- | --- |
| Gateway (timeline US-D4) | `q.m4.experience` | `m1.video.uploaded`, `m1.metadata.updated`, `m3.publish.*` | — |
| Notificaciones (US-D2) | `q.m4.notifications` | `m2.notify.requested` y, si M2 los enlaza, `m3.publish.*` | `m4.team.notified` / `m4.notify.failed` |

Se usan permisos mínimos: M4 solo lee y publica, y M3 declara su exchange.

El destinatario de cada notificación es `ownerId`, que M3 obtiene del JWT de
quien programó la publicación y que M2 copia en `payload.publication` del
`m2.notify.requested`. Solo se acepta si `source` está en
`NOTIFICATIONS_TRUSTED_SOURCES` (por defecto `module-2,module-3`). La
notificación de una publicación completada usa como identificador el mismo
`notificationId` que M2 (UUIDv5 de `correlationId:contentId:publish.completed`),
así que el evento de M3 y la solicitud de M2 nunca generan dos avisos.

Por cada `m2.notify.requested`, M4 guarda el aviso y responde
`m4.team.notified` con `notificationId`, `channel`, `recipientIds`, `status` y
`sentAt`. Si no puede resolver al dueño, responde `m4.notify.failed` con
`retryable=false` y envía la solicitud a la DLQ. Las respuestas no llevan
correos, asuntos ni cuerpos.

## Pasos en la VPS

1. Comprobar que `module2-event-store` está arriba: declara las colas y bindings.
2. Crear un usuario de RabbitMQ para M4 y otro para M3 (sin reutilizar el de M2):

   ```sh
   docker compose -f docker-compose.prod.yml exec rabbitmq rabbitmqctl add_user m4 'CLAVE_M4'
   docker compose -f docker-compose.prod.yml exec rabbitmq rabbitmqctl set_permissions -p / m4 '^$' '^pubtube\.events.*' '^q\.m4\..*'
   docker compose -f docker-compose.prod.yml exec rabbitmq rabbitmqctl add_user m3 'CLAVE_M3'
   docker compose -f docker-compose.prod.yml exec rabbitmq rabbitmqctl set_permissions -p / m3 '^pubtube\.events$' '^pubtube\.events$' '^$'
   ```

3. En `envsModulos/envmodulo3`: `EVENT_TRANSPORT=amqp` y
   `AMQP_URL=amqp://m3:CLAVE_M3@rabbitmq:5672/`. Sin esto, M3 solo escribe
   los eventos en su log.
4. Añadir al `.env` de M4 el bloque "Integración por RabbitMQ" de
   [m4-vps.env.example](m4-vps.env.example), con `RABBITMQ_URL` del usuario `m4`
   y la contraseña real de `module4-db` en `GATEWAY_TIMELINE_DATABASE_URL`.
5. Recrear en orden:

   ```sh
   docker compose -f docker-compose.prod.yml config --quiet
   docker compose -f docker-compose.prod.yml up -d --no-deps --wait module3-api
   docker compose -f docker-compose.prod.yml up -d --no-deps --wait notifications-service
   docker compose -f docker-compose.prod.yml up -d --no-deps --wait gateway
   ```

6. Verificar: `rabbitmqctl list_consumers` debe mostrar un consumidor en
   `q.m4.experience` y otro en `q.m4.notifications`. Programar una publicación
   con un usuario de prueba y comprobar que aparece en `/api/events/stream` y,
   al completarse, en `/api/notifications` de ese usuario.

Para revertir, volver a `EVENTS_SOURCE=mock` y `NOTIFICATIONS_CONSUMER_ENABLED=false`
y recrear los dos servicios. Los mensajes pendientes quedan en las colas durables.

## Dependencias de otros módulos

- **M2:** la saga compara `event.type` con `m3.publish.*`, pero M3 publica
  `type=publish.*` con routing key `m3.publish.*`. Hasta que lo alineen, la saga
  no arranca con eventos reales y no habrá `m2.notify.requested`. Mientras tanto,
  basta con enlazar `m3.publish.completed` y `m3.publish.failed` a
  `q.m4.notifications` para que M4 notifique directamente.
- **M3:** publicar con `EVENT_TRANSPORT=amqp` (paso 3).
