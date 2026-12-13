# Validación posterior al despliegue DEV

Fecha 2026-12-12 20:53–20:55 UTC. Estado **VERIFICADO EN DEV** para los checks enumerados, no para integración de negocio. `develop` y la ejecución Actions #62 apuntan a `eb2648b2c7b5dbfaf4a1bf466e07f024dac1cb41`; los ocho jobs pasaron. Las imágenes ARM64 se descargaron de GHCR y los contenedores activos declaran esa revisión OCI.

Revalidación de solo lectura 2026-12-13 01:16 UTC: los tres contenedores propios M4 continúan `healthy` con los mismos digests y la etiqueta OCI `eb2648b2c7b5dbfaf4a1bf466e07f024dac1cb41`; `/api/health` y `/openapi.json` responden 200, y `/api/dashboard` y `/api/notifications` sin credenciales responden 401. No se desplegaron PRs #22–#26. En la misma inspección, M1 aparecía reiniciándose; no se intervino al ser un servicio de otro equipo. Esta condición impide validar operaciones end-to-end de contenido hasta que M1 esté saludable.

Revalidación de solo lectura 2026-12-13 01:56 UTC: M4 continúa con los mismos tres digests, SHA OCI `eb2648b2c7b5dbfaf4a1bf466e07f024dac1cb41` y healthchecks healthy; health 200, OpenAPI 200 y rutas protegidas sin JWT 401. M1 ahora reporta health `unhealthy`; no se intervino. Las PR #24–#27 siguen sin integrar/desplegar. No hubo escrituras en DEV.

Revalidación de solo lectura 2026-12-13 01:58 UTC: Gateway, Dashboard API y Notifications siguen `healthy` con los mismos digests y SHA OCI; `GET /api/health` y `/openapi.json` dieron 200, mientras `/api/dashboard` y `/api/notifications` sin JWT dieron 401. M1 estaba `Restarting (1)`; no se modificó. Las PR #24–#27 permanecen sin integrar/desplegar, por tanto el código de esas ramas no es el desplegado. No se hicieron escrituras en DEV.

Revalidación adicional 2026-12-13 02:02 UTC: los tres servicios M4 siguen `healthy`, SHA OCI `eb2648b2c7b5dbfaf4a1bf466e07f024dac1cb41`; health y OpenAPI responden 200, dashboard y notificaciones sin JWT responden 401. M1 continuaba `Restarting (1)`. No se actualizaron contenedores ni se escribieron datos.

| Servicio | Imagen anterior | Digest activo SHA-256 | Estado | WUD |
|---|---|---|---|---|
| Gateway | `pubtube-gateway:dashboard-private`, ID `b4a9e2406e5fcf50031061a690556c917a0fbcd3e1c6d58cd39ba4b89691d3b8` | `b3dda73eb8db8df3c4bb23dd78e5b43f64b57be65ef88d941977931fc0bf8749` | healthy | false |
| Dashboard | Sin contenedor activo | `c36d1c403c276d92b0d22a2d9497bbf8bfc03c03a8ea9783de84b054312114b3` | healthy | false |
| Notificaciones | ID `dc24a1ebe397f2983e58e042d3b622f0434ac277b4b34a6928df9e5f53ef4a6b`, etiqueta GHCR antigua | `a9af7046d244dd1423cdf13174d0dd318ec28e24a50603bfe34e9f94763d6a40` | healthy | false |

Se aplicó una [superposición versionada](../../../deploy/dev/docker-compose.m4-eb2648b.override.yml), sin reemplazar el Compose base ni recrear dependencias. La superposición activa está en `/opt/pubtube-mod4/docker-compose.m4-eb2648b.override.yml`; esta diferencia temporal respecto al archivo base queda documentada. Las tres referencias son inmutables, por lo que WUD no las actualizará automáticamente. WUD está configurado para el archivo base: no reactivarlo antes de integrar una estrategia de actualización compatible con la superposición.

Las migraciones existentes de notificaciones se verificaron antes de recrear: `001_notifications.sql` ya estaba registrada. No se alteró ningún esquema para el dashboard. Se crearon respaldos privados de Compose, entorno y secreto afectado en `/opt/pubtube-mod4/backups/m4-rollout-20261212-eb2648b`; no se imprimieron sus valores. La imagen anterior de Gateway se conserva; la anterior de notificaciones se etiquetó `pubtube-notifications:rollback-eb2648b`. El rollback Compose validado está en ese directorio: desde `/opt/pubtube-mod4`, usar el Compose base y `backups/m4-rollout-20261212-eb2648b/rollback.override.yml`, con `up -d --no-deps` solo para los servicios a revertir. No eliminar volúmenes. Verificar luego health, autenticación y conectividad; el dashboard nuevo se detiene únicamente tras comprobar dependencias.

## Pruebas

- `/api/health` 200; dashboard, notificaciones y SSE sin JWT 401; `/openapi.json` 200.
- Con JWT de prueba firmado localmente, sin imprimirlo ni guardar credenciales: notificaciones para usuario 200, token de servicio 403; dashboard 503 (fuente no disponible), fecha inválida 422; SSE usuario 503 (política de propiedad no disponible), servicio 403.
- Gateway alcanza dashboard `/api/health` y notificaciones `/health`, ambos 200 por red interna. Los healthchecks comprueban proceso, no readiness de la fuente de dashboard.
- El dashboard publicado en `eb2648b` aún no expone `/ready` (respuesta 404), porque la proyección conectable está en el PR #24 y todavía no forma parte de `develop`; no se debe interpretar el health 200 como fuente sincronizada.
- Preflight desde origen no configurado responde 400; falta definir el origen real del frontend y validarlo.
- M1, M2, M3, RabbitMQ y bases se mantuvieron activos; no se comprobaron flujos de negocio completos.

No se ha identificado un nombre DNS público configurado. El Gateway escucha en el puerto 8000 de todas las interfaces; la IP global observada del host es privada. Swagger local `http://127.0.0.1:8000/docs`. No se ha verificado accesibilidad pública externa.
