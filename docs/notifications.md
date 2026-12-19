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

El contrato actual de M2 genera `m2.notify.requested` para publicaciones completadas y documenta un `notificationId` estable, `contentId` y el evento de publicación dentro de `publication`; al completar o fallar, la Saga espera `m4.team.notified` o procesa `m4.notify.failed`. La revisión de dependencias de M2 advierte que la solicitud actual no aporta destinatario autorizado y que la routing key no está enlazada a la cola M4 observada. Por ello, que el payload incluya un campo `ownerId` no se considera un hecho contractual ni prueba de identidad. La cola `q.m4.experience` también recibe eventos `m3.publish.*`, pero es otra entrada. M4 no debe consumir ambas para la misma notificación sin deduplicación semántica acordada. La entrada autoritativa para notificaciones `scheduled` y `failed` sigue pendiente de acuerdo: la Saga actual de M2 solo solicita una notificación al completar.

M3 `dev` ya incluye `ownerId` en los tres eventos `publish.*`; su rama de trabajo de ownership fue integrada y publica evidencia de mensajes leídos del broker. El valor identifica al dueño persistido, pero puede ser `null` en publicaciones antiguas o un `client_id` de servicio que no representa una cuenta. M1 `develop` también incluye `ownerId` en sus eventos de carga y metadatos. Estos campos permiten atribución, no resolución de correo. Ni `GET /api/auth/me` (que representa a la cuenta autenticada) ni el endpoint de publicaciones resuelven un UUID arbitrario a email para un worker; se requiere una fuente autorizada acordada entre equipos. No se deduce un destinatario global ni se consulta directamente la base de M3.

Hay una diferencia de versión pendiente entre módulos: M1 publica los eventos de ownership con envelope v2, mientras el esquema genérico de M2 fija `version` en 1. Confirmar compatibilidad antes de consumir eventos M1. El esquema genérico de M2 deja `payload` como objeto abierto, por lo que `ownerId` de M3 no queda excluido por ese esquema; esto no sustituye pruebas de integración.

Compose de producción conecta RabbitMQ y el servicio a `messaging-internal`. Confirmar transporte real de M3, bindings, credenciales, cola y resolver antes de habilitar el consumidor. El ensayo de transporte siguiente no demuestra que M3 publique ni que exista una resolución autorizada.

## US-D3.T1 · Proveedor SMTP

El adaptador vive en `notifications-service/notifications_app/smtp.py` y usa
solo la biblioteca estándar (`smtplib`, `email` y `asyncio`). La interfaz
`NotificationDelivery` y los objetos `NotificationMessage`, `DeliveryResult` y
`EmailAttachment` están en `delivery.py`; el adaptador webhook T2 implementa el
mismo puerto. Cada llamada hace un único intento: el adaptador
no aplica backoff ni reintentos, y devuelve `result.retryable` junto con la
clasificación `transient`, `permanent`, `authentication` o `configuration` para
que US-D3.T3 mantenga una sola política de reintentos.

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

La prueba opt-in `tests/test_delivery_mailpit.py` usa el mismo sink para ejercitar
el dispatcher T3: genera un UUID y un email sintético `@localhost.test`, y solo
permite `localhost`, loopback o el nombre de servicio `mailpit` en el puerto
1025. El outbox de esta prueba es en memoria; no habilita el consumidor, no
requiere un destinatario real y no prueba RabbitMQ ni la persistencia PostgreSQL.
Desde `notifications-service/`, con Mailpit local ya iniciado:

```sh
M4_MAILPIT_TEST_ENABLED=true M4_MAILPIT_SMTP_HOST=127.0.0.1 \
  python -m pytest -q tests/test_delivery_mailpit.py
```

La integración T3 queda simulada hasta la aceptación SMTP de Mailpit y el buzón
se puede inspeccionar en `http://localhost:8025`. Esta prueba no se ejecuta en
CI salvo que se active explícitamente con `M4_MAILPIT_TEST_ENABLED=true`.

### Proveedor SMTP gratuito en DEV/VPS

Se puede usar un relay con plan gratuito vigente, por ejemplo [Brevo SMTP](https://help.brevo.com/hc/en-us/articles/360001005870-SMTP-relay), sujeto a sus límites y condiciones actuales. Crear el remitente/dominio en el panel del proveedor, generar la credencial SMTP y suministrarla únicamente en el `.env` de la VPS o en el gestor de secretos. Como configuración inicial, usar el host del proveedor, puerto `587`, `SMTP_USE_TLS=true` y `SMTP_USE_SSL=false`; el puerto `465` requiere SSL/TLS implícito ([referencia de puertos de Brevo](https://help.brevo.com/hc/en-us/articles/10905415650322-Which-SMTP-port-should-I-use-Port-587-465-or-2525)). No publicar la contraseña, el token ni la cuenta del relay en este repositorio.

### Garantías y límites

- La cola de M2 y el `notificationId` determinista son la base para la
  deduplicación del worker; este adaptador no persiste estado de entrega.
- La confirmación de SMTP significa que el servidor remoto aceptó el mensaje,
  no que llegó al buzón. Si se pierde la respuesta después de `DATA`, repetir
  puede generar un duplicado: el comportamiento real es como máximo
  *at-least-once* para el intento del proveedor.
- US-D3.T3 debe persistir el estado por evento, destinatario y canal antes de
  confirmar RabbitMQ, coordinar su política de reintentos con `retryable` y no
  añadir una segunda capa de reintentos dentro de SMTP.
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

En Compose de producción, `notifications-service` usa la red externa
`notifications-egress` para alcanzar relays SMTP y endpoints HTTPS. Esta red
habilita salida de red general; no filtra por puerto ni restringe el destino.
Los proveedores permanecen desactivados por defecto y validan su propia
configuración/destino, pero la política de egress por protocolo/host debe
aplicarse en firewall o infraestructura si es requisito del despliegue.

## US-D3.T2 · Webhooks Slack y Discord

`notifications_app/webhook.py` implementa `WebhookProvider` para Slack Incoming
Webhooks y Discord Webhooks usando el mismo puerto `NotificationDelivery` que
SMTP. Cada llamada es un único POST asíncrono; no ejecuta su propia política de
reintentos. 200/204 indican aceptación HTTP, 429 y 5xx son transitorios, 401/403
son fallos de autenticación y los demás 4xx/redirecciones son permanentes. El
429 entrega `retry_after_seconds` a la política común T3. La aceptación HTTP no
garantiza que una persona haya leído el mensaje.

La configuración exige HTTPS, dominio y ruta oficiales, rechaza credenciales,
query/fragmentos y no sigue redirecciones. Discord desactiva menciones parseadas;
Slack escapa menciones y `link_names` queda desactivado. No se mandan adjuntos ni
se registran URLs/cuerpos. Una URL de destino debe coincidir exactamente con la
URL configurada. Las URLs son secretos y los canales destino deben autorizarse.

El proveedor tiene un `WebhookDestinationResolver` owner-scoped, pero solo un
doble está implementado: no existe resolver productivo, el servicio compone los
adaptadores sin resolver y no hay envío automático. Sin un destino autorizado,
la entrega se rechaza. Los proveedores y variables están opt-in (`WEBHOOK_ENABLED=false`);
la integración con eventos y la persistencia de entrega siguen siendo trabajo de
T3/integración, no quedan resueltas por esta rama de proveedor.

Pruebas focalizadas: `pytest -q tests/test_webhook.py`, con
`httpx.MockTransport`; no contactan Slack ni Discord reales.

## US-D3.T3 · Plantillas y política de reintento

`notifications_app/templates.py` renderiza los tipos de publicación documentados
(`publish.scheduled`, `publish.completed` y `publish.failed`) en texto y HTML.
Escapa los valores para HTML, exige los campos necesarios y rechaza los tipos de
evento sin plantilla. El fallo no incluye el campo libre `reason`, que podría
contener datos internos. Acepta una identidad autorizada neutral para webhook o
un `AuthorizedRecipient` con email para SMTP; la plantilla no resuelve ni valida
la propiedad del evento.

`notifications_app/retry.py` ofrece `DeliveryRetryPolicy`, compartida por los
adaptadores de entrega. Reintenta únicamente resultados transitorios, hasta el
límite configurado, con backoff exponencial determinista y acotado (por defecto:
tres intentos totales, con esperas de 1 y 2 segundos; máximo 30). Si un proveedor
expone un `retry_after_seconds` finito y no negativo, se respeta hasta ese máximo.
Los resultados exitosos o deshabilitados, los errores permanentes y los fallos
de autorización no se reintentan. Los
adaptadores siguen realizando un solo intento cada uno.

### Decisiones M4 para T3

- T3 es una capa determinista y neutral respecto del proveedor: solo renderiza
  eventos permitidos y calcula decisiones de reintento. No se usa un LLM ni un
  agente para redactar mensajes o decidir destinatarios. El harness agéntico del
  repositorio es tooling de desarrollo (briefs/reportes), no un runtime de
  notificaciones ni una prueba de envío.
- Los valores interpolados se validan y escapan para HTML; `reason` nunca se
  incluye. `publish.failed` con `attempt=0` significa que la publicación venció
  antes de iniciar un intento y usa una plantilla distinta; valores negativos,
  booleanos y no enteros se rechazan.
- El adaptador de prueba normaliza únicamente `m2.notify.requested`, usando su
  `notificationId` UUID estable y esperando `publication.ownerId`; rechaza el
  evento directo M3 en ese mismo ingreso para evitar dos rutas de entrega. Sin
  embargo, M2 no tiene hoy destinatario autorizado contractual: ese campo no se
  debe consumir en producción hasta resolver el bloqueo M2-01. `scheduled` y
  `failed` también quedan fuera hasta acordar su contrato. El normalizador exige
  envelope v1, IDs UUID, timestamp zonificado y los campos que actualmente
  esperan las pruebas, no sustituye la validación del contrato entre módulos.
- `delivery_events.py` valida esa forma y guarda solo campos permitidos por la
  plantilla; no conserva `reason`, emails ni URLs. `DeliveryIngestor` crea un
  intent por canal y su `handle` confirma RabbitMQ solo después de que el outbox
  durable termine de persistir. Si el insert falla, no hace ACK. Requiere además
  `NotificationCommandTrustPolicy`; `source` dentro del JSON es solo dato y no
  prueba procedencia. No existe implementación productiva de esa política.
- La idempotencia de entrega debe incluir hecho/notificación, UUID de
  destinatario y canal. La migración `003_notification_deliveries.sql` y
  `DeliveryOutboxRepository` implementan ese ledger, incluyendo lease recuperable,
  reintento diferido y resultados terminales. La garantía con SMTP/webhooks es
  at-least-once: una caída después de que el proveedor acepte y antes de guardar
  el resultado puede causar un duplicado.
- La política de T3 es exclusivamente para intentos del proveedor: tres
  intentos totales, backoff 1/2 segundos (acotado a 30), solo para resultados
  transitorios y respetando `retry_after_seconds` válido hasta el tope. El
  adaptador hace un intento por llamada. Retry/DLQ del broker y reintentos de la
  Saga M2 son capas distintas; no deben multiplicarse accidentalmente ni
  sustituir el registro del resultado de entrega.
- `DeliveryDispatcher` invoca un proveedor por intento, resuelve identidad por
  canal y persiste sent/retry_wait/failed. Un owner ausente, un email sin
  `AuthorizedRecipient` o un proveedor no configurado falla cerrado. Webhook usa
  una identidad autorizada sin requerir que se resuelva un email.

El outbox y el dispatcher todavía no están conectados al `NotificationConsumer`
ni compuestos en el ciclo de vida del servicio. No hay planner productivo de
preferencias/canales ni target resolver de email/webhook. Tampoco hay publicador
durable de `m4.team.notified` / `m4.notify.failed` que cierre la Saga M2. Por eso
esta ruta permanece desactivada y no debe presentarse como integración terminada.

Las pruebas unitarias del pipeline usan repositorio/proveedores/resolvers falsos;
las pruebas SMTP/webhook usan dobles locales. `test_delivery_outbox_integration.py`
requiere `M4_TEST_DATABASE_URL` hacia `m4_isolated_test`; no es evidencia de una
ejecución con PostgreSQL si esa variable no está configurada. El ciclo de
desarrollo sigue `ANALYZE → PLAN → IMPLEMENT → VERIFY → REVIEW → DECIDE`; el
harness ayuda a declarar alcance y criterios, pero no ejecuta agentes ni valida
el broker o proveedores externos.

## US-D3.T4 · Pruebas de envío integradas (infraestructura local)

`docker-compose.t4.yml` levanta exclusivamente PostgreSQL, RabbitMQ y Mailpit
para pruebas. Los puertos se publican solo en loopback; la red de los servicios
es interna, PostgreSQL/RabbitMQ usan `tmpfs` y no se usan credenciales productivas. Usar un
proyecto Compose exclusivo para que el `down` quede limitado a estos recursos:

```powershell
docker compose -f docker-compose.t4.yml -p pubtube-t4 --profile t4 up -d --wait

$env:M4_TEST_DATABASE_URL = "postgresql://m4test:m4test@127.0.0.1:55432/m4_isolated_test"
$env:M4_TEST_RABBIT_URL = "amqp://m4test:m4test@127.0.0.1:5679/"
$env:M4_MAILPIT_TEST_ENABLED = "true"
$env:M4_MAILPIT_SMTP_HOST = "127.0.0.1"
$env:M4_MAILPIT_SMTP_PORT = "1026"
python -m pytest -q tests/test_delivery_t4_integration.py

docker compose -f docker-compose.t4.yml -p pubtube-t4 --profile t4 down --remove-orphans -v
```

La prueba RabbitMQ publica un comando M2 de fixture dos veces, exige que una
sola intención quede en PostgreSQL y consulta el commit desde el wrapper de ACK
antes de confirmar cada mensaje. La matriz PostgreSQL cubre fallo transitorio,
fallo permanente y reanudación del reintento después de recrear el repositorio;
también comprueba que un lease vencido pueda reclamarse. El caso SMTP entrega a
una dirección sintética `@localhost.test` exclusivamente mediante Mailpit y
verifica el estado `sent` persistido. La bandeja de Mailpit está en
`http://localhost:8026`.

Estas pruebas solo aceptan la base dedicada `m4_isolated_test`, RabbitMQ en
loopback y Mailpit en loopback/puertos documentados. Si falta una variable de
servicio se omite el caso correspondiente; un endpoint no local o una base con
otro nombre provoca fallo antes de modificar datos. Ejecutarlas contra un
proyecto Compose limpio y en serie: `claim_due` trabaja sobre las filas debidas
del outbox de esa base aislada.

Los sobres M2, la política de confianza y el planner son fixtures explícitos;
esto prueba la infraestructura y los límites M4, no resuelve el contrato de
destinatario/procedencia ni la topología de retry/DLQ de M2. No se publica una
respuesta a la Saga; ese extremo permanece bloqueado por el contrato externo.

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
