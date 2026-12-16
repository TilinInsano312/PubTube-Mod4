# Actualización DEV de M4 a d6c21ef

Estado al 16 de diciembre de 2026 · Preparada y validada localmente. Despliegue pendiente de acceso SSH.

## Evidencia

El OpenAPI de DEV incluye GET /api/events/stream y GET /api/dashboard, pero falta GET /api/notifications/stream. Con sesión se observó 404 para esta última ruta, 503 para actividad y 503 «Dashboard aggregation is not available». La revisión exacta de los contenedores requiere leer sus etiquetas OCI en la VPS. La última [intervención documentada](../../docs/reportes/sprint-review/11_VALIDACION_POST_DESPLIEGUE.md) dejó imágenes fijas de eb2648b.

El archivo docker-compose.m4-d6c21ef.override.yml fija los índices de la [CI de develop](https://github.com/TilinInsano312/PubTube-Mod4/actions/runs/49453262047). Se verificaron amd64 y arm64 en GHCR. Con variables de prueba, el modelo Compose solo cambia gateway, dashboard-api y notifications-service. El dashboard usa el historial de M3 y el JWT del usuario. Notificaciones habilita SSE y conserva la configuración del consumidor del Compose base.

## Antes de activar

1. Identificar proyecto y archivos Compose activos mediante las etiquetas de los tres contenedores. Registrar imágenes, digests, revisión OCI y estado. Respaldar en privado el Compose, los overrides, el entorno y la base de notificaciones. Conservar las imágenes previas por digest.
2. Comparar los archivos efectivos con develop. Preservar ajustes locales, redes y estado de los consumidores. Confirmar jwt_secret, pubtube-network, module4-internal, resolución de module3-api:8000 y coherencia de algoritmo, audiencia y emisor con M3. Verificar GET /api/publish en M3 y que el dashboard de DEV admita lectura directa. Si usa proyección persistente, conservarla y revisar la sincronización antes de cambiar el modo.
3. Ejecutar scripts/ops/check_gateway.py por stdin dentro del Gateway antes y después. La comprobación distingue salud y contrato HTTP. No prueba datos autenticados. Revisar la migración aditiva 002_notification_stream.sql, aplicada al arrancar con bloqueo transaccional.
4. Validar el modelo con docker compose config --quiet usando la base efectiva y el nuevo archivo en lugar del override anterior. Confirmar que los puertos y los servicios ajenos a M4 no cambian. Recrear individualmente con up -d --no-deps --wait en orden dashboard-api, notifications-service, gateway. Comprobar salud tras cada paso.
5. Verificar desde la UI con sesión de prueba el dashboard, los filtros, el historial de notificaciones y el SSE con su heartbeat. Verificar aislamiento de dos cuentas. Mantener la actividad privada deshabilitada hasta acreditar origen y propietario de eventos y disponer de almacenamiento durable. No usar eventos simulados para validar DEV.

## Reversión

Ante fallos, restaurar los archivos privados y las imágenes anteriores de los servicios afectados en orden inverso con --no-deps. Volver a verificar salud y sesión. Conservar los volúmenes y la migración aditiva. No sobrescribir datos nuevos con una copia anterior.
