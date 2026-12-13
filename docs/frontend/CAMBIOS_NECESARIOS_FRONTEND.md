# Cambios necesarios en frontend para integrar M4

Inspección de solo lectura del checkout `/home/ubuntu/PubTube-ui`, rama `feature/frontend-pipeline`, HEAD `83b5517c0211beef33dfb09f97e3ced0a07a5bb3`, con cambios locales preexistentes conservados. Contratos contrastados con M4 `origin/develop` `eb2648b2c7b5dbfaf4a1bf466e07f024dac1cb41` y referencias M1/M2/M3 citadas en [dependencias](../reportes/sprint-review/03_DEPENDENCIAS_OTROS_MODULOS.md). Son indicaciones para el equipo frontend, no cambios efectuados ni prueba de integración con DEV. La publicación real en YouTube no está autorizada para pruebas.

## P0 — Origen del Gateway y dashboard

**Archivo y función:** `src/api/dashboard.api.ts`, `buildDashboardUrl`; `.env.example`. El cliente añade `/dashboard` a `VITE_API_BASE_URL`, que en el ejemplo es `http://localhost:8000`. Solicita así `/dashboard`. En cambio, `src/shared/api/http.ts` agrega rutas completas `/api/content/...` a esa misma raíz.

**Esperado:** usar una sola convención: `VITE_API_BASE_URL` como origen sin `/api`, y `GET /api/dashboard?from=YYYY-MM-DD&to=YYYY-MM-DD`. Incluir `Authorization: Bearer <access-token>` y `X-Correlation-Id` opcional. Una respuesta exitosa existente tiene `{ "status": "ok", "data": { "scheduled": 0, "published": 0, "failed": 0 } }`; 503 indica fuente no disponible, no cero publicaciones. El servicio revisado carece de fuente real conectada; no está comprobado que devuelva datos en DEV. **Dependencia:** desarrollo y validación de fuente M4 y contrato de propiedad M3.

```ts
const base = import.meta.env.VITE_API_BASE_URL.replace(/\/+$/, '')
const url = new URL('/api/dashboard', base)
url.searchParams.set('from', '2026-12-01')
const result = await fetch(url, { headers: { Authorization: `Bearer ${accessToken}` } })
if (result.status === 503) showUnavailable()
else if (!result.ok) handleHttpError(result.status)
else renderDashboard((await result.json()).data)
```

El token del ejemplo se obtiene mediante el gestor de sesión; no introducirlo en `VITE_*`, URL, repositorio ni logs. Configurar en DEV el origen exacto permitido por CORS únicamente tras verificar el despliegue.

## P0 — Sesión, Bearer, cookies y CSRF

**Archivo y función:** `src/shared/api/http.ts`, `apiRequest`; `src/api/dashboard.api.ts`, `getDashboardCounts`. Ambos usan `fetch` sin adjuntar Bearer; no se identificó cliente de registro/login/refresh/logout ni un gestor de sesión en `src/` inspeccionado.

**Esperado:** crear un gestor de sesión con token de acceso en memoria, agregar Bearer a operaciones protegidas y conservar correlación. Usar `POST /api/auth/login` con `{email,password,remember}`; respuesta M3 revisada incluye `access_token` y cookie de refresh HttpOnly. Usar `POST /api/auth/refresh` y `POST /api/auth/logout` con `credentials: 'include'`, cabecera `X-CSRF-Protection` y origen permitido; `GET /api/auth/me` exige Bearer. La cookie, su `Secure`, `SameSite`, ruta, proxy y CORS con credenciales deben validarse en el navegador y DEV. No repetir automáticamente una escritura cuyo resultado sea incierto. **Dependencia:** configuración real de sesión M3 y CORS Gateway; prueba E2E pendiente.

```ts
const headers = new Headers({ 'Content-Type': 'application/json' })
const login = await fetch(`${base}/api/auth/login`, {
  method: 'POST', headers, credentials: 'include',
  body: JSON.stringify({ email, password, remember: false }),
})
if (!login.ok) throw new Error(`HTTP ${login.status}`)
const { access_token: accessToken } = await login.json()
// En refresh/logout, enviar X-CSRF-Protection y credentials: 'include'.
```

La conexión SSE nativa `EventSource` no permite establecer Bearer; usar `fetch` con `ReadableStream` y parser SSE completo, reconexión controlada y `Last-Event-ID`, como en [EVENTOS_SSE.md](EVENTOS_SSE.md). El endpoint `GET /api/events/stream` está deliberadamente cerrado (503) sin política autorizada; no presentar eventos de prueba como reales.

## P1 — Errores y estados de carga

**Archivo y función:** `src/shared/api/http.ts`, getter `ApiError.code`; `src/features/dashboard/useDashboardCounts.ts`, `load`; `src/features/dashboard/DashboardView.vue`. El getter lee `body.error`, pero M4 también utiliza `{status:'error',code,message}` y el middleware puede devolver `{detail:...}`. El composable conserva estados de carga/error/vacío, aunque inicializa y restablece contadores a cero al fallar.

**Esperado:** normalizar `code`, `error`, `message` y `detail`; distinguir 401 (sesión), 403 (prohibido), 422 (entrada), 429 (espera), 503 (fuente no disponible), 504 (timeout) y error de red. Mostrar vacío solo tras 200 con cero registros confirmados; en error no presentar los ceros como reales. Cualquier operación conserva su método y ruta; por ejemplo `GET /api/dashboard` usa Bearer y devuelve el envelope documentado arriba. **Dependencia:** contrato de fuente y estado de sincronización M4 aún pendiente.

```ts
const code = typeof body?.code === 'string' ? body.code : body?.error
const message = body?.message ?? body?.detail ?? `HTTP ${response.status}`
if (response.status === 503) showUnavailable(message)
```

## P1 — Carga y metadatos

**Archivo y función:** `src/features/studio/api/content.api.ts`, `uploadVideo`, `getContentHistory`, `updateMetadata`; `src/features/studio/components/UploadScreen.vue` y `MetadataEditorScreen.vue`. Ya hay cálculo SHA-256, progreso y carga por partes; las llamadas al Gateway carecen de sesión. El PUT directo a la URL prefirmada es la excepción explícita al uso exclusivo del Gateway.

**Esperado:** usar Bearer para `POST /api/content/init`, `GET /api/content/upload/{sessionId}/status`, `GET /api/content/{sessionId}/part/{partNumber}`, `POST /api/content/upload/{sessionId}/complete` y `PUT /api/content/{contentId}/metadata`; incluir correlationId y JSON cuando corresponda. `init` devuelve `uploadSessionId`, la URL prefirmada devuelve `{url}`, y `complete` devuelve `contentId` según el cliente actual; validar estos contratos contra M1 desplegado. El PUT binario a la URL prefirmada no debe recibir el Bearer del Gateway; almacenamiento debe autorizar el origen de UI y exponer `ETag`. El flujo y la propiedad del contenido no se han verificado en DEV. **Dependencia:** M1, almacenamiento y sesión M3.

```ts
const r = await fetch(`${base}/api/content/${encodeURIComponent(contentId)}/metadata`, {
  method: 'PUT', headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json', 'X-Correlation-Id': crypto.randomUUID() },
  body: JSON.stringify({ title: 'Prueba DEV', description: 'Prueba', tags: ['test'], visibility: 'private' }),
})
if (!r.ok) handleHttpError(r.status)
```

## P1 — Datos reales, programación y notificaciones

**Archivos:** `src/features/studio/components/LibraryScreen.vue` importa `LIBRARY_FIXTURES`; `src/features/studio/StudioWorkspace.vue` deshabilita programación, actividad y notificaciones; `src/features/dashboard/DashboardView.vue` entrega lista vacía para detalle.

**Esperado:** conectar el catálogo únicamente después de confirmar aislamiento de M1 (`GET /api/content`); construir pantalla de programación con `POST /api/publish/schedule` y consulta `GET /api/publish/{publishId}/status`, Bearer y contratos de M3. La programación debe permanecer deshabilitada para demostración hasta confirmar modo oficial de simulación y flujo real seguro. Incorporar notificaciones con Bearer: `GET /api/notifications?unreadOnly=true&limit=20&offset=0`, `GET /api/notifications/unread-count`, `POST /api/notifications/{id}/read` y `POST /api/notifications/read-all`. Listado exitoso responde `{status:'ok',data:{notifications:[...]}}`; marcado individual de ajeno devuelve 404. No existe todavía un flujo productivo comprobado de eventos a notificaciones. **Dependencias:** M1/M3, contratos M2/M3 y trabajos pendientes de M4.

```ts
const response = await fetch(`${base}/api/notifications?unreadOnly=true&limit=20&offset=0`, {
  headers: { Authorization: `Bearer ${accessToken}` },
})
if (!response.ok) handleHttpError(response.status)
else renderNotifications((await response.json()).data.notifications)
```

No asumir que las rutas documentadas ya estén operativas en la imagen desplegada: verificar SHA y pruebas de DEV posteriores al despliegue. La lista completa y los estados están en [ENDPOINTS.md](ENDPOINTS.md), y los requisitos que siguen bloqueando la integración en [03_DEPENDENCIAS_OTROS_MODULOS.md](../reportes/sprint-review/03_DEPENDENCIAS_OTROS_MODULOS.md).
