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

## SMTP y PR #46

`reports_delivery.ReportDeliveryPort` define una integración estrecha que recibe propietario, run, bytes exactos y correlation ID, y devuelve estado. No hay adaptador productivo registrado porque falta una fuente autorizada de destinatarios. Cuando se pide correo, el PDF queda guardado y la entrega se marca `blocked` con `RECIPIENT_UNAVAILABLE`. Un doble de pruebas puede inyectar el puerto en `app.state.report_delivery`; no se usa como configuración productiva. El contador Prometheus `pubtube_report_delivery_total` vive en `app.state.report_delivery_total`, para no ocupar ese nombre: antes compartían atributo y, con `REPORTS_EMAIL_ENABLED=true`, la ruta llamaba `deliver_report` sobre el contador y marcaba `DELIVERY_UNAVAILABLE`.

El PR #46 sigue abierto. Tras integrarlo, Notifications debe aceptar un comando interno autenticado y acotado a reportes: `runId`, `ownerId` verificado, artefacto PDF o referencia privada, SHA-256, nombre de archivo y correlation ID. Su `DeliveryWorker` debe resolver destinatario autorizado, cargar el adjunto `application/pdf` y aplicar **su** política de reintentos; Dashboard solo refleja el resultado. No crear otra cola, registro de entregas, proveedor ni migración `003` en Notifications. El contrato debe validar identidad del servicio, alcance, propietario y checksum, y no ser público en Gateway. Una pérdida de confirmación SMTP puede causar duplicados.

En la prueba local, el `SMTPProvider` existente envió el PDF sintético a Mailpit usando `StaticRecipientResolver`; el adjunto descargado de Mailpit coincidió byte por byte. Eso valida el adaptador, no una entrega E2E productiva.

## Configuración y seguridad

`REPORTS_ENABLED`, `REPORTS_DATABASE_URL`, `REPORTS_SCHEDULER_ENABLED`, `REPORTS_SCHEDULER_INTERVAL_SECONDS`, `REPORTS_MAX_ROWS`, `REPORTS_MAX_DATE_RANGE_DAYS`, `REPORTS_MAX_PDF_SIZE_BYTES`, `REPORTS_RETENTION_DAYS`, `REPORTS_MAX_SCHEDULES_PER_USER`, `REPORTS_MAX_CONCURRENT_JOBS`, `REPORTS_EMAIL_ENABLED`. En producción el scheduler permanece deshabilitado hasta disponer de autorización de trabajos. Compose conecta Dashboard a `module4-db`. No se guarda JWT ni correo del navegador. No se aceptan rutas de archivo ni URLs externas. Las consultas SQL parametrizan valores y las búsquedas incluyen `owner_id`; recursos ajenos devuelven 404. Prometheus usa etiquetas de resultado, nunca IDs de usuario.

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
