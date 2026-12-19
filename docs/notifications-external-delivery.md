# US-D3 · Email y webhook

Las entregas externas están apagadas mientras no se configure un canal.
Para eventos directos de M3, provisionar en RabbitMQ una cola dedicada con sus
bindings de retry y DLQ según el contrato existente del consumidor. Vincular
solo las routing keys deseadas, por ejemplo `m3.publish.completed` y
`m3.publish.failed`. La cola `q.m4.notifications` de M2 recibe solicitudes
`m2.notify.requested` y requiere su propio resolver.

Configurar `NOTIFICATIONS_CONSUMER_ENABLED=true`, `RABBITMQ_URL`,
`NOTIFICATIONS_RABBITMQ_QUEUE` y
`NOTIFICATIONS_RECIPIENT_RESOLVER=notifications_app.publication_notifications:resolve`.
En `NOTIFICATIONS_PUBLICATION_EVENTS`, listar los tipos del envelope separados
por comas, por ejemplo `publish.completed,publish.failed`. Este resolver
requiere infraestructura RabbitMQ de confianza y un productor M3 que emita
`payload.ownerId` desde el propietario persistido.

Para email, configurar `NOTIFICATIONS_SMTP_HOST`, `NOTIFICATIONS_SMTP_PORT`,
`NOTIFICATIONS_SMTP_FROM`, y las credenciales del proveedor cuando las exija.
`NOTIFICATIONS_SMTP_STARTTLS` vale `true` por defecto.
`NOTIFICATIONS_EMAIL_RECIPIENTS` es un objeto JSON de UUID de propietario a
dirección verificada, provisionado por el operador. Usar los secretos del
entorno de despliegue para credenciales y URLs.

Para webhook, configurar `NOTIFICATIONS_WEBHOOK_PROVIDER` como `slack` o
`discord` y `NOTIFICATIONS_WEBHOOK_URL` como el endpoint HTTPS del canal de
equipo autorizado. El resolver de ejemplo emite mensajes de estado genéricos.

La creación de la notificación y sus entregas es transaccional. Cada canal
tiene su propio estado. Los fallos transitorios se reintentan hasta tres
intentos totales, con esperas de 30 y 60 segundos. Los fallos permanentes
quedan en `failed`. Si el proceso cae después de que el proveedor acepta el
envío y antes del commit, puede haber una reentrega externa.
