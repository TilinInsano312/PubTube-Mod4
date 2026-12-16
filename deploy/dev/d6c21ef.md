# Actualización DEV de M4 a d6c21ef

Estado al 16 de diciembre de 2026 · Desplegada en DEV. Integración parcial.

## Evidencia

Antes del cambio, el OpenAPI de DEV incluía GET /api/events/stream y GET /api/dashboard, pero faltaba GET /api/notifications/stream. Con sesión se observó 404 para esta última ruta, 503 para actividad y 503 «Dashboard aggregation is not available». Las etiquetas OCI de los tres contenedores confirmaron eb2648b. La última [intervención documentada](../../docs/reportes/sprint-review/11_VALIDACION_POST_DESPLIEGUE.md) dejó imágenes fijas de eb2648b.

El archivo docker-compose.m4-d6c21ef.override.yml fija los índices de la [CI de develop](https://github.com/TilinInsano312/PubTube-Mod4/actions/runs/49453262047). Se verificaron amd64 y arm64 en GHCR. Con variables de prueba, el modelo Compose solo cambia gateway, dashboard-api y notifications-service. El dashboard usa el historial de M3 y el JWT del usuario. Notificaciones habilita SSE y conserva la configuración del consumidor del Compose base.

## Antes de activar

1. Identificar proyecto y archivos Compose activos mediante las etiquetas de los tres contenedores. Registrar imágenes, digests, revisión OCI y estado. Respaldar en privado el Compose, los overrides, el entorno y la base de notificaciones. Conservar las imágenes previas por digest.
2. Comparar los archivos efectivos con develop. Preservar ajustes locales, redes y estado de los consumidores. Confirmar jwt_secret, pubtube-network, module4-internal, resolución de module3-api:8000 y coherencia de algoritmo, audiencia y emisor con M3. Verificar GET /api/publish en M3 y que el dashboard de DEV admita lectura directa. Si usa proyección persistente, conservarla y revisar la sincronización antes de cambiar el modo.
3. Ejecutar scripts/ops/check_gateway.py por stdin dentro del Gateway antes y después. La comprobación distingue salud y contrato HTTP. No prueba datos autenticados. Revisar la migración aditiva 002_notification_stream.sql, aplicada al arrancar con bloqueo transaccional.
4. Validar el modelo con docker compose config --quiet usando la base efectiva y el nuevo archivo en lugar del override anterior. Confirmar que los puertos y los servicios ajenos a M4 no cambian. Recrear individualmente con up -d --no-deps --wait en orden dashboard-api, notifications-service, gateway. Comprobar salud tras cada paso.
5. Verificar desde la UI con sesión de prueba el dashboard, los filtros, el historial de notificaciones y el SSE con su heartbeat. Verificar aislamiento de dos cuentas. Mantener la actividad privada deshabilitada hasta acreditar origen y propietario de eventos y disponer de almacenamiento durable. No usar eventos simulados para validar DEV.

## Reversión

Ante fallos, restaurar los archivos privados y las imágenes anteriores de los servicios afectados en orden inverso con --no-deps. Volver a verificar salud y sesión. Conservar los volúmenes y la migración aditiva. No sobrescribir datos nuevos con una copia anterior.

## Resultado en DEV · 16 de diciembre de 2026

A las 18:22 UTC se aplicó el override en /opt/pubtube-mod4 sobre docker-compose.prod.yml. El respaldo privado backups/m4-rollout-20261216-182151-d6c21ef contiene los archivos anteriores, los IDs de contenedor y el dump de M4 con índice legible por pg_restore. La comparación de IDs confirmó que únicamente se recrearon dashboard-api, notifications-service y gateway. Los tres pasaron sus healthchecks, con cero reinicios y revisión OCI d6c21ef70f01e6426c35b0071a9b911fe4523ad4. Se verificó la migración 002_notification_stream.sql.

- PASS Registro 201, login 200, perfil propio 200 y logout 204 desde Chrome. Historial de notificaciones 200 y SSE 200 text/event-stream con heartbeat. No se publicó contenido ni se comprobó entrega de eventos de negocio.
- PASS Salud de M1, M2, M3, dashboard y notificaciones desde Gateway. El dashboard alcanza M3 por la red interna y puede leer el archivo JWT.
- FAIL Dashboard 503 Publication history unavailable. El OpenAPI interno de M3 desplegado no incluye GET /api/publish. Requiere actualizar M3 y comprobar el contrato por usuario.
- FAIL Biblioteca 500. PostgreSQL de M1 registró ausencia de videos.thumbnail_url y outbox_events. Tampoco figura metadata_versions en el esquema activo. Requiere migración de M1 que preserve los datos.
- FAIL Actividad e historial por correlación 503. Falta acreditar propiedad de los eventos desde los emisores y aplicar el contrato en M2 y M4. Mantener el aislamiento hasta verificarlo.
- FAIL Persistencia en Chrome por HTTP. La cookie Secure no se guarda y refresh devuelve 401. Pendiente origen HTTPS para UI y proxy, build con origen compatible y transporte protegido entre VPS.

Para revertir, usar docker-compose.prod.yml y docker-compose.m4-eb2648b.override.yml respaldados, sin retirar volúmenes. El override anterior no debe combinarse con el nuevo.
