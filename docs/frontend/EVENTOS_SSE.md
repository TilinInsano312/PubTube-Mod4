# Eventos SSE autenticados

Estado: **PENDIENTE** de integración y despliegue seguro. El timeline tiene un adaptador PostgreSQL durable en PR #27, pero su migración y consumo quedan opt-in y no están desplegados. El modo RabbitMQ exige almacenamiento y una política de propietario explícita; está deshabilitado por defecto hasta que M1/M3 garanticen `ownerId` derivado de identidad autenticada y M2 confirme topología. Eventos sin propietario verificable no se distribuyen. El Gateway DEV actual conserva su configuración previa y no prueba este cambio.

Ruta de trabajo: `GET /api/events/stream`, cabecera `Authorization: Bearer …`; opcional `correlationId` y `Last-Event-ID`. Los mensajes pueden incluir `id`, `event` y `data` JSON; `: heartbeat` es comentario. `correlationId` solo filtra, no concede acceso. La API nativa `EventSource` no permite añadir cabecera Bearer; usar `fetch` y procesar SSE, o una librería SSE compatible con cabeceras. Nunca poner JWT en query string.

Las notificaciones privadas tienen la ruta independiente `GET /api/notifications/stream`. Usa el mismo Bearer JWT y `Last-Event-ID`, pero recupera el cursor desde PostgreSQL acotado al destinatario. Está desactivada por defecto mediante `NOTIFICATIONS_STREAM_ENABLED=false`; no debe confundirse con el timeline de eventos, que sigue bloqueado sin una política de propiedad verificable.

Ejemplo ilustrativo para lectura de una conexión; no ofrece reconexión automática ni procesamiento de todos los campos SSE, así que usar un parser SSE completo en producción:

```ts
async function leerEventos(base: string, jwt: string, signal: AbortSignal) {
  const response = await fetch(`${base}/api/events/stream`, {
    headers: { Authorization: `Bearer ${jwt}`, Accept: 'text/event-stream' }, signal,
  })
  if (!response.ok || !response.body) throw new Error(`SSE HTTP ${response.status}`)
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += value.replace(/\r\n/g, '\n')
      let end: number
      while ((end = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, end)
        buffer = buffer.slice(end + 2)
        if (frame.startsWith(':')) continue
        // Entregar frame a un parser SSE completo antes de procesar su JSON.
        console.debug('Evento recibido')
      }
    }
  } finally { await reader.cancel() }
}
```

Reconectar solo tras verificar autorización: conservar el último `id` procesado por usuario, volver a enviar `Last-Event-ID` como cabecera, aplicar backoff y detenerse ante 401/403 hasta renovar sesión. En el timeline en memoria el replay es limitado y volátil: informar al usuario si no puede recuperarse el historial. Evitar registrar contenido privado en consola. La reconexión no sustituye una fuente histórica autorizada.

## Notificaciones privadas

Abrir con `fetch` y un token de usuario (`kind=user`, `sub` UUID). Omitir la última cabecera al conectar por primera vez.

```http
GET /api/notifications/stream
Authorization: Bearer <JWT>
Accept: text/event-stream
Last-Event-ID: <UUID de notificación procesada>
```

Respuesta 200 con `Content-Type: text/event-stream` (puede incluir charset UTF-8), `Cache-Control: no-cache` y `X-Accel-Buffering: no`. Ejemplo de dos tramas, cada una terminada por una línea vacía:

```text
id: 7c364cab-2db7-4a8f-bdc9-302b49c958c1
event: notification
data: {"id":"7c364cab-2db7-4a8f-bdc9-302b49c958c1","recipient":"99c16a30-23cf-4e04-ae95-ea0760001e94","channel":"in-app","subject":"Publicación completada","body":"Tu video fue publicado correctamente.","read":false,"created_at":"2026-12-14T12:00:00Z"}

: heartbeat

```

Sin cursor se reproduce el historial persistido del usuario en orden de secuencia ascendente, incluidas las leídas. Con cursor se empieza después del UUID indicado. Deduplicar por `data.id`, igual al `id` SSE, independiente del identificador RabbitMQ. Guardar el cursor por cuenta tras procesar la trama completa. Ignorar el comentario de reposo (aproximadamente cada 14 s). Cancelar la conexión al cambiar de cuenta.

Antes del 200, un 400 indica cursor vacío, inválido, desconocido o ajeno. Descartarlo y resincronizar por cuenta. Un 401 requiere renovar la autenticación y un 403 requiere identidad de usuario válida. Ante 503 (deshabilitado o indisponible) aplicar espera progresiva. Respetar `Retry-After` si el Gateway limita solicitudes con 429. Tras el 200, expiración o fallo cierran el flujo. Comprobar la sesión y reconectar con el último cursor procesado.
