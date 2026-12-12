# Guía de integración frontend

Estado general: **PENDIENTE** de integración de extremo a extremo. Utilizar el Gateway como origen único salvo la URL prefirmada de carga y los flujos externos expresamente autorizados. Consultar [endpoints y estados](ENDPOINTS.md), [errores](ERRORES.md), [SSE](EVENTOS_SSE.md) y [compatibilidad UI](MATRIZ_COMPATIBILIDAD_UI.md). No presentar fixtures como datos reales. Los ejemplos siguientes describen la rama revisada; no aseguran que el código esté integrado o desplegado.

La URL base debe ser el origen del Gateway, por ejemplo `https://gateway.example`, sin `/api` final. En el checkout UI revisado existe una discrepancia entre el cliente de dashboard y el de contenido; hay que corregirla en el frontend y verificar CORS antes de integrar. No colocar secretos en `VITE_*`, ni JWT en URLs, logs o almacenamiento público. Conservar el access token temporalmente en memoria; el navegador administra la cookie HttpOnly de refresh.

## Sesión

M3 revisado acepta registro `{displayName,email,password}` y login `{email,password,remember}`. Login devuelve `access_token` y cookie de refresh; refresh y logout exigen `X-CSRF-Protection` y origen permitido. El navegador debe poder enviar cookies al Gateway y recibir `Set-Cookie`; `credentials: 'include'` requiere CORS explícito compatible con credenciales. Comprobar atributos de cookie y configuración real de M3 antes de producción o DEV.

```ts
const base = 'https://gateway.example' // configurar en la aplicación
let token: string | undefined

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  headers.set('X-Correlation-Id', crypto.randomUUID())
  return fetch(`${base}${path}`, { ...init, headers, credentials: 'include' })
}
async function login(email: string, password: string) {
  const r = await request('/api/auth/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password, remember: false }),
  })
  if (!r.ok) throw new Error(`Login HTTP ${r.status}`)
  token = (await r.json()).access_token
}
async function refresh() {
  const r = await request('/api/auth/refresh', {
    method: 'POST', headers: { 'X-CSRF-Protection': '1' },
  })
  if (!r.ok) { token = undefined; throw new Error(`Refresh HTTP ${r.status}`) }
  token = (await r.json()).access_token
}
async function logout() {
  try {
    const r = await request('/api/auth/logout', {
      method: 'POST', headers: { 'X-CSRF-Protection': '1' },
    })
    if (!r.ok) throw new Error(`Logout HTTP ${r.status}`)
  } finally { token = undefined }
}
```

Para recuperar sesión al cargar la aplicación, intentar refresh una sola vez; si falla, mostrar login. Para una solicitud idempotente que devuelve 401, renovar como máximo una vez y volver a solicitarla. No repetir automáticamente una escritura cuyo resultado sea incierto. `GET /api/auth/me` permite consultar el perfil tras obtener token. El flujo no ha sido probado contra el DEV desplegado.

## Contenido y publicación

La UI inspeccionada contiene el cliente multipart en `src/features/studio/api/content.api.ts`: calcula SHA-256, inicia sesión de carga, consulta partes existentes, obtiene URLs prefirmadas, hace `PUT` de partes al almacenamiento y completa enviando los ETags. Requiere un archivo de prueba identificable; no publicar videos reales en YouTube. Los destinos y CORS de las URLs deben verificarse con M1 y almacenamiento.

```ts
// Tras completar la carga y recibir contentId real de M1:
const metadata = { title: 'Prueba DEV', description: 'Contenido de prueba', tags: ['test'], visibility: 'private' }
const update = await request(`/api/content/${encodeURIComponent(contentId)}/metadata`, {
  method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(metadata),
})
if (!update.ok) throw new Error(`Metadatos HTTP ${update.status}`)

// Solo con contenido autorizado y mecanismo de simulación oficial de M3 confirmado:
const scheduled = await request('/api/publish/schedule', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ contentId, scheduleAt: '2027-01-01T12:00:00Z', timezone: 'UTC' }),
})
if (!scheduled.ok) throw new Error(`Programación HTTP ${scheduled.status}`)
```

La fecha es ilustrativa: usar una fecha futura válida y confirmar que el entorno está en modo de simulación oficial antes de crear publicaciones. Las llamadas de escritura no se han verificado en DEV. Consultar el estado mediante `GET /api/publish/{publishId}/status`; no usar `/now`, no existe en M3 revisado.

## Dashboard, notificaciones y tiempo real

```ts
const dashboard = await request('/api/dashboard?from=2026-12-01&to=2026-12-12')
if (dashboard.status === 503) {
  // Mostrar indisponible; no representar cero como dato real.
} else if (!dashboard.ok) throw new Error(`Dashboard HTTP ${dashboard.status}`)
else { const result = await dashboard.json(); /* renderizar result.data */ }

const notifications = await request('/api/notifications?unreadOnly=true&limit=20&offset=0')
if (!notifications.ok) throw new Error(`Notificaciones HTTP ${notifications.status}`)
const page = await notifications.json()
```

El dashboard y la entrega real de notificaciones permanecen pendientes de comprobación y de contratos externos. Las nuevas acciones para marcar leídas y contar no leídas pertenecen a la rama de trabajo, no se deben asumir desplegadas. El SSE debe permanecer pendiente de validación de aislamiento: [guía de conexión SSE](EVENTOS_SSE.md).
