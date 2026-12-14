# Notificaciones persistentes de M4

`GET /api/notifications?unreadOnly=true` requiere un Bearer JWT validado por el Gateway con `kind=user` y `sub` UUID de M3. Solo consulta ese `sub`; el claim `user_id` y parámetros como `userId` no seleccionan destinatario. Un JWT de servicio recibe 403; sin token o con token inválido, el middleware existente devuelve 401 y `WWW-Authenticate: Bearer`. Errores de servicio usan `{ "status": "error", "code": "NOTIFICATIONS_UNAVAILABLE", "message": "Notifications are temporarily unavailable" }` con 503. FastAPI documenta además 422 si el filtro booleano es inválido. `X-Correlation-ID` se conserva mediante el middleware existente. Swagger: `/docs` y `/openapi.json`.

Respuesta 200 (también para lista vacía):

```json
{"status":"ok","data":{"notifications":[{"id":"7c364cab-2db7-4a8f-bdc9-302b49c958c1","recipient":"99c16a30-23cf-4e04-ae95-ea0760001e94","channel":"in-app","subject":"Ejemplo","body":"Mensaje","read":false,"created_at":"2026-12-10T12:00:00Z"}]}}
```

La lista REST usa `limit=50` (máximo 100) y `offset=0`, con creación descendente. `unreadOnly=true` limita a no leídas.

## Configuración y migraciones

Para una VPS ya configurada, [m4-vps.env.example](m4-vps.env.example) contiene solo las variables nuevas que se agregan al `.env` existente. No contiene credenciales reales.

El servicio independiente `notifications-service` es dueño de PostgreSQL y las migraciones. El Gateway valida el JWT y lo reenvía al servicio por la red privada; el servicio vuelve a validar firma, expiración, `kind` y `sub`, sin confiar en cabeceras de identidad. Compose crea PostgreSQL 16 privado en `module4-internal`, con volumen `module4-pg-data`. Los valores locales se pueden configurar con `M4_POSTGRES_USER`, `M4_POSTGRES_PASSWORD` y `M4_POSTGRES_DB`; en producción son obligatorios y deben suministrarse desde el entorno de despliegue. No usar credenciales locales en producción. Debido a que Compose construye una URL, usar credenciales seguras que no requieran codificación URL o configurar una URL correctamente codificada al ejecutar fuera de Compose. El servicio espera el healthcheck de PostgreSQL, aplica migraciones antes de arrancar y el Gateway espera el healthcheck del servicio. La migración versionada es transaccional, serializada con advisory lock e idempotente. Respalde el volumen antes de actualizar; no editar migraciones ya aplicadas, añadir nuevas versiones.

```sh
# Docker local: inicia base, servicio de notificaciones y Gateway
JWT_SECRET='clave-local-de-al-menos-32-caracteres' docker compose up --build -d gateway
# El servicio se puede ejecutar independientemente con PostgreSQL accesible:
python -m pip install -r notifications-service/requirements-dev.txt
cd notifications-service
export NOTIFICATIONS_DATABASE_URL='postgresql://module4:local_password@localhost:5432/module4'
export JWT_SECRET='clave-local-de-al-menos-32-caracteres'
python -m notifications_app.migrate
uvicorn notifications_app.main:app --host 127.0.0.1 --port 8005
# En otra terminal, configurar NOTIFICATIONS_URL=http://localhost:8005 y JWT_SECRET
# iguales en el Gateway. Usar un JWT de usuario de M3 válido.
curl -H "Authorization: Bearer $USER_TOKEN" 'http://localhost:8000/api/notifications?unreadOnly=true'
```

La base Compose no publica puertos al host; para ejecutar el Gateway fuera de Compose hay que proporcionar un PostgreSQL accesible explícitamente. Para ensayos con una base PostgreSQL desechable:

```sh
cd gateway
TEST_NOTIFICATIONS_DATABASE_URL='postgresql://module4:local_password@localhost:5432/module4_test' pytest -q tests
```

Las pruebas truncan `notifications`: nunca apuntar a datos compartidos. CI crea PostgreSQL real; sin variable, las pruebas de base se omiten y se debe informar esa limitación.

## Interfaz para US-D2.T1

El consumidor opcional de `notifications_app/consumer.py` requiere una cola dedicada y un resolver autorizado. No hay endpoint público de escritura. Debe comprobar el contrato de eventos, determinar destinatarios autorizados y entregar un UUID de usuario por destinatario. Usar el identificador estable del evento, no uno nuevo por entrega. Por ejemplo, desde código síncrono:

```python
from uuid import UUID
from notifications_app.repository import NotificationInput, NotificationRepository

repository = NotificationRepository(database_url)
inserted = repository.store(NotificationInput(
    event_id=event_id, recipient=UUID(recipient_id),
    channel=channel, subject=subject, body=body,
))
# inserted=False significa que ese evento/destinatario ya estaba guardado.
# Confirmar la entrega RabbitMQ solo después de que store retorne; ante error, reintentar.
```

La unicidad `(event_id, recipient)` persiste tras reinicios y permite el mismo evento para varios usuarios; el suscriptor debe garantizar que `event_id` sea estable y globalmente único entre sus productores. No se guardan credenciales, tokens ni mensajes en logs. `created_at` procede de PostgreSQL como `timestamptz` y se serializa con zona UTC; `read` comienza en falso. `event_id` es metadato interno de idempotencia y no se expone en la respuesta.

`notify.team` se describe con destinatarios, canal, asunto y cuerpo, pero es necesario acordar el formato y correspondencia de destinatarios con UUID de usuario. M2 documenta `m4.team.notified`; confirmar semántica y routing key antes de consumirlo. Eventos de publicación M3 carecen de destinatario. M3 guarda `owner_id` internamente, pero `GET /api/publish/{publish_id}/status` no lo expone, por lo que no existe allí un contrato para resolverlo; se necesita acuerdo entre equipos antes de crear notificaciones para esos eventos. No se deduce un destinatario global.

Compose de producción conecta RabbitMQ y el servicio a `messaging-internal`. Confirmar transporte real de M3, bindings, credenciales, cola y resolver antes de habilitar el consumidor. El ensayo de transporte siguiente no demuestra que M3 publique ni que exista una resolución autorizada.

## Push privado US-D2.T3

[Contrato SSE para PubTube-ui](frontend/EVENTOS_SSE.md#notificaciones-privadas). El servicio aplica 001 y 002 al arrancar. Reutiliza `store`, la unicidad por evento y destinatario y `stream_after` con su índice de secuencia. No se requiere otra migración, consumidor ni estado del timeline. El servicio consulta cada 2 s en reposo. El Gateway limita la inactividad del upstream a 35 s. La plantilla Nginx de /api/ desactiva buffering y permite 60 s entre lecturas. Confirmar el proxy efectivo y configurar el origen exacto en `GATEWAY_CORS_ORIGINS` antes de habilitarlo fuera de pruebas.

Desde la raíz, usar exclusivamente un proyecto local desechable y un puerto libre. Ejecutar en un entorno aislado sin tráfico externo. El script crea notificaciones sintéticas con el repositorio y lee el Gateway por HTTP. El último comando elimina los datos del proyecto de prueba.

```sh
(
  export GATEWAY_PORT=18053 M4_POSTGRES_DB=t3_sse_test JWT_SECRET="$(openssl rand -hex 32)"
  export NOTIFICATIONS_STREAM_ENABLED=true OTEL_TRACES_EXPORTER=none GATEWAY_CORS_ORIGINS=https://ui.example
  docker compose --env-file /dev/null -p pubtubet3 up -d --build --no-deps --wait module4-db notifications-service gateway &&
  docker compose --env-file /dev/null -p pubtubet3 exec -T -e TEST_GATEWAY_PORT=18053 notifications-service python - < scripts/integration/notifications_sse.py
)
docker compose --env-file /dev/null -p pubtubet3 down -v
```

## Deuda técnica abierta de US-D2.T1

El 14 de diciembre de 2026, `test_real_broker_to_postgres` falló en `notifications-service/tests/test_consumer_integration.py:66` tanto en T3 como en una copia intacta de `develop` (`4dcba83`). La prueba esperaba una fila y observó cero. Una consulta posterior en el entorno aislado de T3 encontró una fila. La prueba consulta las filas antes de comprobar la cola de descarte y sale del bucle cuando recibe el mensaje inválido. Una carrera entre ambas operaciones es una hipótesis pendiente de confirmar.

Para reproducir, desde `notifications-service/` ejecutar `pytest -q tests/test_consumer_integration.py` con `M4_TEST_RABBIT_URL` y `M4_TEST_DATABASE_URL` apuntando a RabbitMQ y PostgreSQL desechables (base `m4_isolated_test`). Para cerrar la deuda, verificar de forma repetible que la reentrega persista exactamente una fila y que el mensaje inválido llegue a la cola de descarte. T3 conserva intactos el consumidor y la prueba.

**Integración real con M3 pendiente.** La prueba del consumidor usa un resolver de prueba y el ensayo SSE inserta datos sintéticos. Sigue pendiente validar una publicación real con destinatario autorizado y JWT de M3.
