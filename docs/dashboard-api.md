# API del dashboard

`GET /api/dashboard` devuelve los conteos de publicaciones programadas,
publicadas y fallidas dentro de un rango temporal opcional. El Gateway exige Bearer,
aplica rate limiting y conserva los filtros. Dashboard valida el JWT de usuario
antes de leer publicaciones. Una sesión inválida devuelve 401. Una identidad
de servicio carece de autorización para los conteos personales.

## Filtros

| Parámetro | Requerido | Formato |
| --- | --- | --- |
| `from` | No | `YYYY-MM-DD` o timestamp ISO con zona, por ejemplo `2026-10-01T00:00:00Z` |
| `to` | No | `YYYY-MM-DD` o timestamp ISO con zona, por ejemplo `2026-10-05T18:00:00-03:00` |

Ambos límites son inclusivos. Una fecha sin hora representa el inicio del día
UTC para `from` y el final del día UTC para `to` (23:59:59.999999). Los timestamps
se convierten a UTC. Un límite omitido queda abierto; sin filtros se consulta
todo el rango disponible. `from` no puede ser posterior a `to`.

Se rechazan fechas inexistentes, valores vacíos, timestamps sin zona y valores
numéricos. Los offsets positivos deben codificarse en la URL (`%2B` para `+`).

Ejemplo: `GET /api/dashboard?from=2026-10-01&to=2026-10-05` con la cabecera `Authorization: Bearer <JWT>`.

## Respuestas

Ejemplo de respuesta 200:

```json
{"status":"ok","data":{"scheduled":3,"published":5,"failed":1}}
```

Los conteos son enteros no negativos. Solo el agregador puede confirmar un
resultado vacío con tres ceros; una dependencia ausente nunca se trata como
un dashboard vacío.

Los errores conservan `X-Correlation-Id` y usan:

```json
{"status":"error","code":"INVALID_DATE_RANGE","message":"Use valid ISO dates or timestamps with timezone, with from <= to"}
```

| HTTP | Código | Causa |
| --- | --- | --- |
| 422 | `INVALID_DATE_RANGE` | Fecha o rango inválido |
| 429 | `RATE_LIMIT_EXCEEDED` | Límite D1 excedido; conserva `Retry-After` y headers de límite |
| 500 | `DASHBOARD_ERROR` | Fallo del agregador o conteos que incumplen el contrato |
| 503 | `DASHBOARD_UNAVAILABLE` | Agregador sin registrar o servicio Dashboard inaccesible |
| 504 | `DASHBOARD_TIMEOUT` | Timeout de la fuente de publicaciones o de la conexión al Dashboard |

La normalización de 429 se aplica a esta ruta para conservar el contrato público.
Los mensajes no exponen excepciones internas. Un error HTTP emitido por el
Dashboard conserva su cuerpo y código al pasar por el Gateway.

## Fuente y aislamiento

Con `DASHBOARD_DATABASE_URL` se usa la proyección por propietario. Si aún
no está sincronizada devuelve 503. Sin esa variable, configurar
`DASHBOARD_M3_URL` con el origen interno de confianza de M3 (sin /api).
Compose de producción usa http://module3-api:8000. Sin fuente se devuelve 503.

Dashboard consulta `GET /api/publish` con el Bearer original, X-Correlation-Id
y ownerId derivado del sub validado. Verifica cada propietario y conserva la
versión mayor por publishId. Aplica from/to a scheduleAt, pues M3 filtra por
updatedAt. Cuenta pending como scheduled, published y failed directamente.
Excluye publishing y cancelled. El parámetro state limita los conteos.
La lectura directa solo entrega conteos. items, limit y offset corresponden
a la proyección PostgreSQL.

En modo proyección, `data.items` contiene las filas del propietario, ordenadas
por `scheduled_at` descendente y `publication_id` ascendente. Cada fila incluye
`publication_id`, `content_id`, `owner_id`, `state`, `scheduled_at`,
`published_at` (puede ser null), `updated_at`, `event_id` y `version`.
`limit` (1–100, por defecto 50) y `offset` (por defecto 0) limitan solo las filas.
Los totales abarcan todos los resultados de los filtros de estado y de fecha
programada, con ambos límites de fecha incluidos. Una respuesta de proyección
exitosa incluye `data.syncStatus: "ready"`. Si falta sincronización, el servicio
devuelve `503 DASHBOARD_NOT_SYNCHRONIZED` con `syncStatus` en la raíz.

Máximo de 50 páginas de 200 registros y 20 segundos por consulta. Si el
historial queda incompleto devuelve 503, o 504 al agotar el tiempo. M3 no
garantiza una instantánea entre páginas durante cambios concurrentes.

## Ejecución y observabilidad

`docker compose up --build -d` construye y ejecuta ambos servicios. El Gateway
espera el healthcheck interno del Dashboard (`GET /api/health`). `DASHBOARD_PORT`
configura su escucha y los targets de Prometheus, con 8004 como valor por defecto.
El Dashboard no publica un puerto de host en Compose.

Prometheus consulta el job `pubtube-dashboard`. El servicio expone
`pubtube_dashboard_requests_total` y `pubtube_dashboard_request_duration_seconds`
en `/metrics`, con etiquetas de método, ruta normalizada y estado HTTP. Sus logs
son JSON con `correlationId`, `traceId` y `spanId`; las trazas `dashboard.request`
continúan el contexto W3C recibido desde el Gateway y se exportan al collector
cuando `OTEL_TRACES_EXPORTER=otlp`.
