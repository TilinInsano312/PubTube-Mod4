# Timeline de eventos

Module 4 expone un canal Server-Sent Events (SSE) autenticado para que la UI
reciba cambios del timeline sin recargar la página.

## Endpoint

```text
GET /api/events/stream
Authorization: Bearer <JWT>
X-Correlation-Id: <request-correlation-id>   # opcional
Last-Event-ID: <event-id>                    # opcional, para replay
```

La respuesta usa `Content-Type: text/event-stream`, desactiva el buffering en
NGINX y envía heartbeats `: heartbeat` cuando no hay eventos. El cliente debe
reconectar usando el `retry` anunciado por el servidor y conservar el último
`id` recibido en `Last-Event-ID`.

También se puede filtrar el stream por la correlación del evento:

```text
GET /api/events/stream?correlationId=<event-correlation-id>
```

El header `X-Correlation-Id` identifica la solicitud HTTP y se devuelve en la
respuesta. El `correlationId` del envelope identifica el flujo de negocio y se
mantiene dentro de cada mensaje SSE.

## Envelope

Cada evento válido mantiene este contrato versionado:

```json
{
  "id": "event-123",
  "type": "video.uploaded",
  "version": 1,
  "timestamp": "2026-12-09T12:00:00Z",
  "correlationId": "correlation-123",
  "causationId": "command-456",
  "source": "module2",
  "payload": {}
}
```

El campo `type` también se usa como `event:` en la trama SSE y `id` como
`id:`. Los campos desconocidos del envelope se conservan para que el Gateway
no rompa la compatibilidad cuando M2 agregue metadatos.

## Fuentes y configuración

Por defecto el Gateway usa `EVENTS_SOURCE=mock`. El mock no emite eventos
periódicos salvo que se configure `EVENTS_MOCK_INTERVAL_SECONDS` con un valor
positivo; esto permite pruebas deterministas y demos locales.

Para consumir el broker de M2:

```text
EVENTS_SOURCE=rabbitmq
RABBITMQ_URL=<secreto inyectado en el entorno>
RABBITMQ_EXCHANGE=pubtube.events
RABBITMQ_QUEUE=pubtube.gateway.module4
RABBITMQ_ROUTING_KEYS=video.uploaded,metadata.updated,publish.*,notify.*
```

La fuente RabbitMQ usa un exchange `topic`, valida el envelope antes de
publicarlo en el hub, confirma mensajes válidos y descarta mensajes inválidos.
Los errores de conexión se registran sin incluir la URL ni el payload y se
reintenta la conexión según `RABBITMQ_RECONNECT_SECONDS`. La cola y las
credenciales son configurables; no se almacenan secretos en el repositorio.

## Notificaciones internas

US-D2.T1 reutiliza la fuente RabbitMQ y el mismo flujo de validación con la
fuente mock. Los tipos del envelope que coinciden con `notify.*` o `publish.*`
generan una notificación. El comodín representa un segmento no vacío, como en
el exchange `topic`. Si se personaliza `RABBITMQ_ROUTING_KEYS`, la configuración
debe incluir los bindings de ambas familias para recibirlas desde el broker.

El DTO interno `Notification` contiene `eventId` (el `id` del envelope),
`eventType`, `correlationId`, `timestamp` del evento y `source`.
`event_runtime.notifications.snapshot()` permite a D2.T2 y D2.T3 consultar
las notificaciones en orden de aceptación. El suscriptor las conserva en
memoria y deduplica por `eventId` durante la vida de cada runtime, incluso
después de que el evento salga del replay SSE. Cada réplica y cada reinicio
tienen su propio estado. Este corte cubre la generación interna del DTO.

RabbitMQ confirma el mensaje después de procesar el evento. Ante un fallo
de procesamiento solicita la reentrega y registra el código de error y la
clase de excepción, omitiendo datos del mensaje y detalles de la excepción.

## Límites conocidos

- La integración real depende de que M2 publique `pubtube.events` con los
  routing keys y envelope acordados; hasta entonces el mock permite validar el
  flujo M4 → UI.
- El transporte implementado es SSE. WebSocket queda fuera de este corte.
- El replay es en memoria y está limitado por `EVENTS_REPLAY_SIZE`; al perder
  un ID fuera de esa ventana, el Gateway reenvía la ventana disponible.
- Cada suscripción tiene una cola acotada. Un consumidor demasiado lento se
  desconecta para que pueda recuperar eventos mediante `Last-Event-ID`.

## Observabilidad

Los logs estructurados incluyen `eventId`, `correlationId`, `causationId`,
`eventType`, transporte y código de error cuando corresponda. Prometheus
expone conexiones activas, eventos enviados, errores del stream y lag de
entrega con labels de baja cardinalidad.
