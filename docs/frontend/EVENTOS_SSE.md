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

Reconectar solo tras verificar autorización: conservar el último `id` procesado por usuario, volver a enviar `Last-Event-ID` como cabecera, aplicar backoff y detenerse ante 401/403 hasta renovar sesión. El replay es limitado y volátil: informar al usuario si no puede recuperarse el historial. Evitar registrar contenido privado en consola. La reconexión no sustituye una fuente histórica autorizada.
