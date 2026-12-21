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

`notify.team` se describe con destinatarios, canal, asunto y cuerpo, pero es necesario acordar el formato y correspondencia de destinatarios con UUID de usuario. M2 documenta `m4.team.notified`; confirmar semántica y routing key antes de consumirlo. Los eventos actuales de publicación de M3 pueden transportar `ownerId`, pero no contienen el correo electrónico. Ni `GET /api/auth/me` (que representa a la cuenta autenticada) ni el endpoint de estado constituyen un resolver arbitrario de UUID a correo para un worker; se necesita un contrato autorizado entre equipos antes de crear notificaciones para esos eventos. No se deduce un destinatario global ni se consulta directamente la base de M3.

Compose de producción conecta RabbitMQ y el servicio a `messaging-internal`. Confirmar transporte real de M3, bindings, credenciales, cola y resolver antes de habilitar el consumidor. El ensayo de transporte siguiente no demuestra que M3 publique ni que exista una resolución autorizada.

## US-D3.T1 · Proveedor SMTP

El adaptador vive en `notifications-service/notifications_app/smtp.py` y usa
solo la biblioteca estándar (`smtplib`, `email` y `asyncio`). La interfaz
`NotificationDelivery` y los objetos `NotificationMessage`, `DeliveryResult` y
`EmailAttachment` están en `delivery.py`; un futuro adaptador webhook puede
implementar el mismo puerto. Cada llamada hace un único intento: el adaptador
no aplica backoff ni reintentos, y devuelve `result.retryable` junto con la
clasificación `transient`, `permanent`, `authentication` o `configuration` para
que el `DeliveryWorker` aplique la política única de reintentos.

Antes de crear el mensaje, el worker debe resolver el UUID con
`AuthorizedEmailResolver` (`recipients.py`). El resolver debe devolver un
`AuthorizedRecipient` desde una fuente autorizada; el SMTP adapter rechaza
correos sin esa marca, vuelve a validar la dirección y nunca usa un correo
global o un fallback. `StaticRecipientResolver` solo es un doble de prueba.
Esta tarea no conecta el consumidor RabbitMQ ni envía correo por cada evento.

Uso desde US-D3.T3:

```python
from notifications_app.delivery import EmailAttachment, NotificationMessage
from notifications_app.smtp import SMTPProvider

provider = SMTPProvider.from_environment()
recipient = await resolver.resolve(user_id, correlation_id=correlation_id)
if recipient is not None:
    result = await provider.deliver(NotificationMessage(
        recipient=recipient,
        subject="Publicación lista",
        text_body="La publicación terminó.",
        html_body="<p>La publicación terminó.</p>",
        attachments=(EmailAttachment("informe.pdf", pdf_bytes, "application/pdf"),),
        correlation_id=correlation_id,
        event_id=notification_id,
    ))
    # result.retryable == True solo para una falla transitoria.
```

### Variables de entorno

| Variable | Valor local | Producción/DEV |
| --- | --- | --- |
| `SMTP_ENABLED` | `false` | `true` solo con configuración verificada |
| `SMTP_HOST` | `mailpit` | Host del relay SMTP |
| `SMTP_PORT` | `1025` | `587` con STARTTLS o `465` con SSL/TLS |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | vacíos en Mailpit | Credenciales inyectadas fuera de Git |
| `SMTP_FROM_EMAIL` | `no-reply@localhost.test` | Remitente autorizado por el proveedor |
| `SMTP_FROM_NAME` | `PubTube` | Nombre visible del remitente |
| `SMTP_USE_TLS` | `false` en Mailpit | `true` para STARTTLS |
| `SMTP_USE_SSL` | `false` | `true` solo para TLS implícito |
| `SMTP_TIMEOUT_SECONDS` | `10` | Timeout positivo ajustado al relay |

Si `SMTP_ENABLED=false` o la configuración no es válida, el proceso arranca y
el proveedor queda desactivado. Una entrega solicitada con configuración
inválida devuelve un resultado permanente de configuración; no se intenta
conectar. `SMTP_USE_TLS` y `SMTP_USE_SSL` no pueden estar activos a la vez.

### Desarrollo con Mailpit

Mailpit es un servidor de pruebas local: escucha por defecto SMTP en `1025` y
su interfaz web en `8025`, sin autenticación ni cifrado por defecto ([documentación oficial](https://mailpit.axllent.org/docs/install/)). La imagen
Docker es `axllent/mailpit`; el servicio está en el perfil Compose `smtp` y no
se inicia con el stack normal.

```sh
SMTP_ENABLED=true \
docker compose --profile smtp up --build -d module4-db notifications-service mailpit

# Abrir la bandeja local
# http://localhost:8025
```

Con `SMTP_HOST=mailpit`, `SMTP_PORT=1025`, `SMTP_USE_TLS=false` y
`SMTP_USE_SSL=false`, el worker puede enviar a cualquier dirección de prueba;
Mailpit no entrega mensajes fuera del entorno. Para detener y borrar el buzón
local: `docker compose --profile smtp down -v`.

### Proveedor SMTP gratuito en DEV/VPS

Se puede usar un relay con plan gratuito vigente, por ejemplo [Brevo SMTP](https://help.brevo.com/hc/en-us/articles/360001005870-SMTP-relay), sujeto a sus límites y condiciones actuales. Crear el remitente/dominio en el panel del proveedor, generar la credencial SMTP y suministrarla únicamente en el `.env` de la VPS o en el gestor de secretos. Como configuración inicial, usar el host del proveedor, puerto `587`, `SMTP_USE_TLS=true` y `SMTP_USE_SSL=false`; el puerto `465` requiere SSL/TLS implícito ([referencia de puertos de Brevo](https://help.brevo.com/hc/en-us/articles/10905415650322-Which-SMTP-port-should-I-use-Port-587-465-or-2525)). No publicar la contraseña, el token ni la cuenta del relay en este repositorio.

### Garantías y límites

- La cola de M2 y el `notificationId` determinista son la base para la
  deduplicación del worker; este adaptador no persiste estado de entrega.
- La confirmación de SMTP significa que el servidor remoto aceptó el mensaje,
  no que llegó al buzón. Si se pierde la respuesta después de `DATA`, repetir
  puede generar un duplicado: el comportamiento real es como máximo
  *at-least-once* para el intento del proveedor.
- El consumidor vigente persiste la notificación y las filas de
  `notification_deliveries` en una transacción antes de confirmar RabbitMQ. El
  `DeliveryWorker` de `notifications-service` mantiene los estados y reintentos
  por canal; los adaptadores SMTP/webhook hacen un solo intento por llamada.
- La resolución real de correo por UUID sigue pendiente de un contrato
  autorizado entre M3/M4. `GET /api/auth/me` sirve para la cuenta autenticada,
  pero no se usa como consulta arbitraria desde el worker y M4 no consulta la
  base de M3.

### Pruebas

Las pruebas focalizadas no envían correo real y usan un doble de `smtplib`:

```sh
cd notifications-service
python -m pip install -r requirements-dev.txt
pytest -q tests/test_smtp.py
ruff check --select E4,E7,E9,F notifications_app tests
```

La validación de Compose se ejecuta desde la raíz con
`docker compose config --quiet` y también con el perfil Mailpit. La prueba
manual anterior permite validar MIME, HTML y adjuntos PDF en la interfaz local.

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

## US-D3.T2 · Slack y Discord

`WebhookProvider` implementa el mismo puerto asíncrono `NotificationDelivery` y
retorna `DeliveryResult`. Se crea en el ciclo de vida de notifications-service,
sin aplicar reintentos dentro del adaptador. La integración de entregas por canal
que ya existe en `develop` usa el consumidor y `DeliveryWorker` existentes para
persistir el estado y efectuar envíos cuando se habilita la configuración. Cada
llamada del adaptador hace un solo intento. 200/204 indican aceptación HTTP;
429 y 5xx son transitorios; 400/404/redirecciones son permanentes; 401/403 son
fallos de autenticación. El adaptador no sigue redirecciones ni registra cuerpos
o URLs. `Retry-After` lo procesa el worker; el adaptador no espera ni reintenta.
La aceptación HTTP no garantiza lectura humana.

Variables en `.env` local o secretos de VPS: `WEBHOOK_ENABLED=false`,
`DISCORD_WEBHOOK_URL`, `SLACK_WEBHOOK_URL`, `WEBHOOK_TIMEOUT_SECONDS=10`.
Crear un Incoming Webhook en el canal de Discord o Slack autorizado y guardar
su URL solo en secretos de despliegue. Cada proveedor se desactiva dejando
vacía su propia URL. El servicio arranca con ambos vacíos. Se exigen HTTPS,
hosts oficiales y ruta de webhook; la URL de destino debe coincidir exactamente
con la configurada. El resolver debe acreditar propietario y destino antes de
llamar a `deliver`. `ConfiguredDestinations` aplica una allowlist configurada
por operador; no consulta M3 ni constituye un contrato automático de identidad.
No hay destino global implícito:
los eventos privados, incluidos `publish.scheduled`, `publish.completed`,
`publish.failed` y solicitudes de M2, no se envían hasta que exista un contrato
de destinatarios autorizado. El `type` lógico del sobre AMQP se mantiene
separado de su routing key (`m2.notify.requested`). La cola y retry/DLQ siguen
en el consumidor existente. Los fixtures de prueba son propietarios aislados.
No se envían adjuntos por webhook. El llamador debe evitar incluir secretos y
datos de terceros en asunto o cuerpo.

Pruebas locales: desde `notifications-service`, instalar `requirements-dev.txt`
y ejecutar `pytest -q tests/test_webhook.py`. Usan `httpx.MockTransport`, sin
salida a canales reales. Una prueba real opcional requiere una URL autorizada
inyectada por entorno, un resolver propietario aprobado y un mensaje de prueba
sin datos privados; nunca se ejecuta en CI.

## Entregas persistentes por canal

Cuando se habilita el consumidor, el servicio registra las entregas externas en
la misma transacción que la notificación. Se reutilizan los proveedores SMTP y
webhook de esta guía. El resolver de eventos vigente sigue determinando si el
evento produce una notificación y quién es su propietario.

Configurar `NOTIFICATIONS_DELIVERY_DESTINATIONS` como JSON mediante el entorno
de despliegue. Cada clave es un UUID de usuario autorizado. Ejemplo ficticio:

```json
{"84f5ce4a-47c7-47b9-b38d-8f05a1bade2f":{"email":"cuenta@example.test","webhooks":["discord"]}}
```

Para un canal de equipo (por ejemplo un servidor de Discord donde deben llegar
los avisos de cualquier usuario), usar la clave especial `"*"`:

```json
{"*":{"webhooks":["discord"]}}
```

`"*"` cubre a todo propietario sin entrada propia y nunca habilita email. Una
entrada por UUID tiene prioridad sobre `"*"`.

La lista `webhooks` autoriza los destinos Slack o Discord ya configurados en el
proveedor. Un usuario sin autorización para el canal no recibe una entrega.
El worker reintenta fallos transitorios hasta tres intentos totales y respeta
el tiempo de espera indicado por el proveedor. Una entrega confirmada no se
repite por el fallo de otro canal. Una caída entre la aceptación externa y el
commit puede producir una reentrega.

## US-D3.T3 · Plantillas de publicación

`notifications_app/templates.py` proporciona plantillas deterministas para
`publish.scheduled`, `publish.completed` y `publish.failed`. Escapa los campos
para HTML, valida los campos requeridos y no incluye el `reason` libre de un
evento fallido. No resuelve destinatarios ni establece la procedencia de un
evento.

Las plantillas son una pieza reutilizable, pero el resolver de eventos de
producción aún debe decidir cuándo generar `NotificationInput` y cómo usar estas
plantillas. La composición vigente del worker, la migración
`003_external_delivery.sql` y la política de reintentos son las que ya existen
en `develop`; no se debe desplegar una segunda outbox ni una segunda política
de retries.

## US-D3.T4 · Pruebas locales con servicios desechables

`docker-compose.t4.yml` levanta PostgreSQL, RabbitMQ 4 y Mailpit con datos
temporales y credenciales sintéticas. Los puertos se publican solo en loopback.
La red del stack es bridge (no `internal`) para que Docker Desktop permita que
pytest ejecutado en el host acceda a esos puertos; por tanto, el stack puede
tener salida de red. No conectar datos ni credenciales productivas.

Desde la raíz, iniciar los servicios y ejecutar la suite desde
`notifications-service` en PowerShell:

```powershell
docker compose -f docker-compose.t4.yml -p pubtube-t4 --profile t4 up -d --wait

$env:M4_TEST_DATABASE_URL = "postgresql://m4test:m4test@127.0.0.1:55432/m4_isolated_test"
$env:M4_TEST_RABBIT_URL = "amqp://m4test:m4test@127.0.0.1:5679/"
$env:M4_MAILPIT_TEST_ENABLED = "true"
$env:M4_MAILPIT_SMTP_HOST = "127.0.0.1"
$env:M4_MAILPIT_SMTP_PORT = "1026"
Set-Location notifications-service
python -m pytest -q
Set-Location ..

docker compose -f docker-compose.t4.yml -p pubtube-t4 --profile t4 down --remove-orphans
```

La prueba RabbitMQ declara una cola exclusiva y autoeliminable compatible con
RabbitMQ 4, publica dos veces un evento sintético y comprueba deduplicación y
persistencia PostgreSQL antes del ACK. Las pruebas del worker cubren fallo
transitorio, fallo permanente, recuperación del estado de retry al recrear el
worker y SMTP aceptado por Mailpit. Usan el worker y esquema ya integrados en
`develop`; no prueban un resolver M2/M3 productivo ni la entrega a proveedores
externos.
