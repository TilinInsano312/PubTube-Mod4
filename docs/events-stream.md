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
RABBITMQ_QUEUE=q.m4.experience
```

M2 provisiona el exchange `pubtube.events` y sus bindings. El Gateway verifica
pasivamente la cola durable `q.m4.experience` y conserva los argumentos de M2.
`RABBITMQ_ROUTING_KEYS` no modifica los bindings de una cola provisionada.
Usar la misma red AMQP y vhost de M2. No iniciar otro consumidor del timeline
en la misma cola salvo que se quiera repartir trabajo entre instancias.
La fuente valida el envelope antes de
publicarlo en el hub, confirma mensajes válidos y descarta mensajes inválidos.
Los errores de conexión se registran sin incluir la URL ni el payload y se
reintenta la conexión según `RABBITMQ_RECONNECT_SECONDS`. La cola y las
credenciales son configurables; no se almacenan secretos en el repositorio.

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

### Autorización y estado actual

El stream requiere un JWT de usuario (`kind=user`, con el `sub` validado); los
JWT de servicio no proporcionan permisos de usuario. El historial por
correlationId tampoco concede acceso por conocer ese identificador. Mientras
no exista una fuente autorizada para resolver la propiedad de eventos, SSE y
el historial responden 503 y no entregan eventos. La política de autorización
de SSE es una interfaz inyectable y rechaza por defecto; ninguna propiedad
incluida en un mensaje no verificado es suficiente por sí sola. Una futura
implementación debe validar la procedencia, asignar propiedad fiable y aplicar
la misma comprobación a entrega en vivo y replay. Los fixtures de pruebas no
son contratos acordados ni demuestran integración real.

## Historial por referencia

`GET /api/events/{correlationId}` acepta una referencia UUID y requiere un JWT
de usuario. M4 consulta a M2 y aplica a cada evento la misma política de
fuentes y propietarios que usa el SSE. El resultado `200` contiene
`correlationId` y `events` con envelopes en camelCase ordenados por fecha e ID.
Los eventos sin propietario verificable se excluyen. Una traza inexistente o
sin eventos visibles devuelve el mismo `404`. Una política deshabilitada o una
respuesta fallida de M2 devuelve `503`. Las respuestas `200`, `404` y `503` llevan
`Cache-Control: private, no-store`.

Habilitar `GATEWAY_EVENT_OWNER_CONTRACT_ENABLED` y configurar
`GATEWAY_EVENT_OWNER_TRUSTED_SOURCES` solo para productores cuyo `payload.ownerId`
provenga de una fuente autorizada. La conexión interna a M2 y sus productores
deben estar restringidos a la infraestructura de confianza.
