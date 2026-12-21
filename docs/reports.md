# US-D9 — Informes PDF y programaciones

Estado: implementación local; criterios de diseño propuestos para la historia stretch de 5 SP. Trello solo fija título y estimación.

## Arquitectura y fuentes

Gateway verifica JWT, limita solicitudes y reenvía `/api/reports/*` al Dashboard API. Dashboard verifica de nuevo `kind=user`, obtiene datos, genera el PDF en un hilo, guarda programaciones, ejecuciones y artefactos en la base privada M4. Notifications Service conserva la propiedad exclusiva del SMTP y de la autorización de destinatarios. No se importan módulos entre contenedores.

`DASHBOARD_M3_URL` permite exportar conteos propios mediante el JWT de la solicitud. El documento se marca **Resumido**. `DASHBOARD_DATABASE_URL` activa detalle solo si la proyección de ese propietario está `ready`; en otro caso se devuelve 503 `DASHBOARD_NOT_SYNCHRONIZED`. El issue #33 continúa como dependencia técnica de esa modalidad. `REPORTS_DATABASE_URL` es independiente: permite CRUD e historial sin habilitar una proyección incompleta. M3 GET `/api/publish` usa `publishId`, `ownerId`, `scheduleAt`, versiones y cursor; Dashboard revalida el propietario. M1 y RabbitMQ no son necesarios para la generación manual.

## Endpoints públicos

Todos requieren JWT de usuario válido; `owner_id` siempre sale de `sub`. El Gateway reenvía bytes `application/pdf`, `Content-Disposition: attachment`, `Cache-Control: no-store` y `X-Correlation-Id`.

| Método | Ruta | Resultado |
|---|---|---|
| GET | `/api/reports/pdf?from=2026-12-01&to=2026-12-19&state=published` | PDF directo, 200 |
| POST / GET | `/api/reports/schedules` | Crear (201) / listar (200) |
| GET / PATCH / DELETE | `/api/reports/schedules/{scheduleId}` | Ver, editar, eliminar (204) |
| POST | `/api/reports/schedules/{scheduleId}/run` | Ejecutar con el JWT actual (201) |
| GET | `/api/reports/runs` | Historial paginado |
| GET | `/api/reports/runs/{runId}` | Estado de generación y entrega |
| GET | `/api/reports/runs/{runId}/download` | PDF guardado |

Listas: `limit=1..100`, `offset>=0`. Fechas: ISO con zona o `YYYY-MM-DD` UTC, límites inclusivos de `scheduleAt`; estado `scheduled`, `published` o `failed`. `pending` de M3 equivale a `scheduled`; `publishing` y `cancelled` se excluyen. Un rango superior a `REPORTS_MAX_DATE_RANGE_DAYS` da 422. Otros códigos: 401 token ausente o inválido; 403 token de servicio; 404 recurso ajeno o inexistente; 409 límite de programaciones; 422 filtros y límites; 429 Gateway; 503 fuente o persistencia indisponible y proyección sin sincronizar; 504 timeout de M3. No se responde 200 con conteos ficticios.

Ejemplo de creación:

```json
{"name":"Resumen semanal","frequency":"weekly","local_time":"09:00:00","timezone":"America/Santiago","day_of_week":0,"period_definition":"previous_week","filters":{"state":"published"},"enabled":true,"email_delivery_enabled":false}
```

## PDF

A4, fuente local compatible con español, numeración, tabla multipágina, gráfico de estados y distribución mensual cuando hay detalle. Contiene período, zona horaria, ID, conteos de categorías y tasa de éxito `published/(published+failed)`; si no hay publicaciones finalizadas se indica expresamente. El detalle usa solo ID, contenido, estado, fecha programada y fecha efectiva. No se incluyen errores privados. Resumen y filas se leen en una misma transacción PostgreSQL de aislamiento `REPEATABLE READ`; se rechaza si excede el límite de filas. En modo M3 solo se muestran conteos. ReportLab no accede a recursos externos.

## Persistencia, scheduler y retención

Migración Dashboard `004_reports.sql` crea `m4_report_schedules`, `m4_report_runs`, `m4_report_artifacts` e índices. Un artefacto usa BYTEA, SHA-256, límite de 10 MB en base y vencimiento configurable. El worker elimina los vencidos y cambia el estado del run a `cancelled` con `ARTIFACT_EXPIRED`. Ningún PDF o destinatario se registra en logs.

Frecuencias: diaria, semanal (`0=lunes`), mensual (`1..31`). Para un día mensual inexistente se usa el último día del mes. Hora local ambigua: primera ocurrencia (`fold=0`); hora inexistente por DST: se omite ese día. Se persiste UTC. `previous_day`, `previous_week` y `previous_month` usan la zona IANA elegida; el extremo final es inclusivo. El worker toma como máximo un slot vencido por programación y salta los slots antiguos al siguiente futuro. `FOR UPDATE SKIP LOCKED` y unicidad `(schedule_id, scheduled_for)` previenen duplicación por varios procesos. Las ejecuciones programadas actuales se registran como `blocked` con `OWNER_AUTHORIZATION_UNAVAILABLE`: M3 no ofrece un contrato en producción para autorizar trabajos de M4 por propietario sin token del usuario. Nunca se guarda o fabrica un JWT de usuario. La ejecución manual usa el JWT vigente y puede generar el documento.

Estados de generación: `pending`, `running`, `generated`, `blocked`, `failed`, `cancelled`. Estados de correo: `not_requested`, `pending`, `sent`, `retry_wait`, `blocked`, `failed`. El PDF disponible no depende de SMTP.

## Envío por correo

`reports_delivery.ReportDeliveryPort` define la integración: recibe propietario, run, bytes exactos y correlation ID, y devuelve estado. El adaptador productivo es `SmtpReportDelivery`, que se registra en `app.state.report_delivery` cuando `REPORTS_EMAIL_ENABLED=true`. Usa los mismos `SMTP_*` que Notifications y toma el destinatario **solo** de `REPORTS_EMAIL_DESTINATIONS` (`{"<uuid del dueño>": "<correo>"}`), nunca del request. No acepta `"*"`, porque cada reporte contiene datos de un solo dueño. Resultados: `sent`; `blocked`/`RECIPIENT_UNAVAILABLE` si el dueño no tiene correo configurado; `blocked`/`EMAIL_NOT_CONFIGURED` si falta `SMTP_HOST` o `SMTP_FROM_EMAIL`; y `failed`/`SMTP_ERROR` si el servidor rechaza el envío. En todos los casos el PDF ya quedó guardado. El contador Prometheus se llama `app.state.report_delivery_total` (antes ocupaba el nombre del puerto y bloqueaba toda entrega).

Mejora futura, no requerida para la demo: delegar la entrega en Notifications con un comando interno autenticado (runId, ownerId verificado, referencia privada al PDF, SHA-256 y correlation ID), para reutilizar su política de reintentos y su resolución de destinatarios.

Antes, en una prueba local, el `SMTPProvider` de Notifications envió el PDF sintético a Mailpit usando `StaticRecipientResolver`; el adjunto descargado de Mailpit coincidió byte por byte. Eso valida el adaptador, no una entrega E2E productiva.

## Configuración y seguridad

`REPORTS_ENABLED`, `REPORTS_DATABASE_URL`, `REPORTS_SCHEDULER_ENABLED`, `REPORTS_SCHEDULER_INTERVAL_SECONDS`, `REPORTS_MAX_ROWS`, `REPORTS_MAX_DATE_RANGE_DAYS`, `REPORTS_MAX_PDF_SIZE_BYTES`, `REPORTS_RETENTION_DAYS`, `REPORTS_MAX_SCHEDULES_PER_USER`, `REPORTS_MAX_CONCURRENT_JOBS`, `REPORTS_EMAIL_ENABLED`. Las ejecuciones programadas quedan `blocked` con `OWNER_AUTHORIZATION_UNAVAILABLE` porque el scheduler no tiene un token del dueño para consultar M3; la ejecución manual (`POST /schedules/{id}/run`) sí genera y envía. Compose conecta Dashboard a `module4-db`. No se guarda JWT ni correo del navegador. No se aceptan rutas de archivo ni URLs externas. Las consultas SQL parametrizan valores y las búsquedas incluyen `owner_id`; recursos ajenos devuelven 404. Prometheus usa etiquetas de resultado, nunca IDs de usuario.

## Pruebas y demo

Con entorno Python de Dashboard: `pytest dashboard-api/tests`; para integración, establecer `REPORTS_TEST_DATABASE_URL` a una **base desechable** y ejecutar `test_reports_postgres.py`. Ejecutar `docker compose config`, build Docker, pruebas de UI y GitHub Actions. La prueba manual de Mailpit requiere servidor SMTP local. Demo: iniciar sesión con dos cuentas sintéticas, consultar Dashboard; exportar PDF; crear horario y ejecutar ahora; verificar historial/descarga y 404 con la otra cuenta; habilitar scheduler en entorno de prueba, simular slot vencido y reiniciar; verificar unicidad; enviar adjunto a Mailpit mediante el puerto de pruebas.

## Limitaciones abiertas

- La ejecución automática productiva requiere autorización M3 por propietario; hoy genera un run bloqueado, no un PDF.
- El correo productivo requiere resolver destinatarios autorizados y extender #46 para adjuntos.
- El detalle depende de la sincronización real de la proyección (#33); el modo HTTP solo produce resumen.
- Si el PDF supera los límites sincrónicos, la API devuelve 422. Falta un flujo asíncrono de exportación directa.
- Falta revisión, CI de los PR, merge, despliegue y validación E2E productiva.

### Evidencia sintética

[`examples/reports/us-d9-sample.pdf`](../examples/reports/us-d9-sample.pdf) contiene 75 publicaciones inventadas, tres páginas A4, texto español y una tabla multipágina. No incluye datos de usuarios reales.
