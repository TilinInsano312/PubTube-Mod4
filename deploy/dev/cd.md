# Despliegue centralizado de PubTube en la VPS

El timer `pubtube-m4-deploy.timer` conserva su frecuencia y ejecuta el mismo desplegador bajo el bloqueo `/run/pubtube-m4-deploy.lock`. M4 se mantiene habilitado por defecto. M1, M2 y M3 se habilitan de forma independiente mediante `/var/lib/pubtube-m4/modules.json`. Una ejecución puede terminar con error por un módulo y completar los demás. Cada línea del diario identifica el módulo.

| Módulo | Push que autoriza la publicación | Referencia consultada en GHCR | Servicios gestionados |
| --- | --- | --- | --- |
| M1 | [`sebasinmas/pubtube-modulo1`, `develop`, `ci.yml`](https://github.com/sebasinmas/pubtube-modulo1/blob/develop/.github/workflows/ci.yml) | `ghcr.io/sebasinmas/pubtube-modulo1:develop` | `module1-api` |
| M2 | [`CarlosCienfuegos1/PubTube-Modulo2`, `develop`, `module-gateway-ci.yml`](https://github.com/CarlosCienfuegos1/PubTube-Modulo2/blob/develop/.github/workflows/module-gateway-ci.yml) | `ghcr.io/carloscienfuegos1/pubtube-modulo2:develop` | `module2-api` y `module2-event-store` |
| M3 | [`NahuelCatrileo/DPMod3-2026`, `dev`, `ci.yml`](https://github.com/NahuelCatrileo/DPMod3-2026/blob/dev/.github/workflows/ci.yml) | `ghcr.io/nahuelcatrileo/dpmod3-2026:sha-<SHA>` | `module3-api` |
| M4 | [`TilinInsano312/PubTube-Mod4`, `develop`, `ci.yml`](https://github.com/TilinInsano312/PubTube-Mod4/blob/develop/.github/workflows/ci.yml) | `ghcr.io/tilininsano312/pubtube-mod4:{dashboard-develop,notifications-develop,develop}` | `dashboard-api`, `notifications-service`, `gateway` |

M4 conserva la exigencia de un CI exitoso para la punta de `develop`. Para los otros módulos se toma la ejecución exitosa más reciente del workflow de push correspondiente y se exige que su SHA pertenezca al historial de la rama. Se compara también con las revisiones OCI en ejecución y con el último despliegue registrado para bloquear retrocesos y ramas divergentes. El proceso verifica el índice, los manifests y las configuraciones de AMD64 y ARM64 antes del primer `docker pull`. Exige el SHA completo y el repositorio en las etiquetas OCI, vuelve a verificar la imagen nativa tras el pull, y aplica el digest del índice en Compose. Una etiqueta que cambió hacia otro SHA, una publicación parcial o un fallo de CI dejan el módulo en su versión actual. El almacén clásico puede identificar la imagen por la configuración OCI, y containerd por el índice. La inspección local verifica el digest, plataforma, etiquetas y capas de la configuración verificada. En el arranque se comprueba el manifest nativo reportado por Docker cuando está disponible y se exige cuando el contenedor se identifica por el índice. El journal conserva el manifest anterior para verificar la reversión.

**Publicaciones comprobadas.** M1 en `149b26f53f64`, M2 en `08b42871afda` y M3 en `0bb93b80637e` publicaron ambas arquitecturas con el SHA OCI esperado. El traspaso sigue condicionado al esquema y a la sonda autenticada. Mantener WUD para M1 y M2 hasta completar esos controles.

## Instalación sin recrear servicios

Requisitos del host: Python 3.10+, Docker Compose 2.24.4+, systemd, curl, acceso a GitHub y GHCR y el despliegue [DEV](d6c21ef.md) con [TLS](https.md). Los comandos siguientes se ejecutan como administrador. Usar un checkout revisado de `develop` y conservar el proyecto Compose `pubtube-mod4`.

1. Detener el timer y esperar a que `systemctl is-active pubtube-m4-deploy.service` indique `inactive` o `failed`. Revisar el diario y resolver cualquier `pending.json` con la versión que lo generó antes de sustituir el script. El nuevo script puede leer el formato histórico de M4 cuando se necesita recuperar ese estado.
2. Guardar, con permisos 0700 en el directorio de respaldo, el script instalado, la unidad, el Compose efectivo y sus overrides, `/var/lib/pubtube-m4`, el `.env`, `envsModulos/` y `secrets/`. El respaldo contiene credenciales. Guardar los IDs de las imágenes, los digests y los montajes de los contenedores. Mantener las imágenes previas en el daemon durante la ventana de reversión.
3. Actualizar estos archivos desde el checkout revisado.

   | Origen | Destino | Aplicación |
   | --- | --- | --- |
   | `scripts/ops/deploy.py` | `/usr/local/lib/pubtube-m4/deploy.py` | Instalar con modo 0755. |
   | `deploy/dev/pubtube-m4-deploy.service` | `/etc/systemd/system/pubtube-m4-deploy.service` | Instalar con modo 0644 y ejecutar `systemctl daemon-reload`. Mantiene el bloqueo existente y amplía el tiempo para cuatro módulos. |
   | `docker-compose.prod.yml` | `/opt/pubtube-mod4/docker-compose.prod.yml` | Incorporar los bloques cambiados del diff de esta entrega al Compose efectivo. Hacerlo por módulo al transferir su control. |
   | `deploy/dev/docker-compose.module3-local.override.yml` | `/opt/pubtube-mod4/docker-compose.module3-local.override.yml` | Instalar con modo 0644 para la reversión manual de M3. Aplicarlo únicamente durante esa reversión. |

   Conservar el timer instalado y los dos overrides de M4 `docker-compose.m4-d6c21ef.override.yml` y `docker-compose.m4-tls.override.yml`. El último override habitual sigue siendo `/var/lib/pubtube-m4/images.json`, cuando existe. Los cambios de Compose, unidades y Python se instalan explícitamente. El desplegador consulta metadatos remotos y usa el código instalado en el host.

4. Verificar únicamente M4 con el siguiente comando. Luego se puede reactivar el timer para mantener el CD existente mientras se prepara cada transferencia.

   ```sh
   cd /opt/pubtube-mod4
   /usr/bin/flock -n /run/pubtube-m4-deploy.lock /usr/bin/python3 \
     /usr/local/lib/pubtube-m4/deploy.py --check --module m4
   systemctl start pubtube-m4-deploy.timer
   systemctl list-timers pubtube-m4-deploy.timer
   ```

`--check` consulta CI y GHCR, inspecciona contenedores, lee el estado de migraciones y hace las sondas de salud. No escribe estado, descarga capas, recupera transacciones ni invoca `compose up`. Si hay una recuperación pendiente, devuelve error. Para verificar la sintaxis del Compose efectivo sin imprimir entornos ni secretos, ejecutar `docker compose -p pubtube-mod4` con la cadena habitual de `-f` y `config --quiet`.

## Aprobación de esquema y comprobaciones

Crear `/etc/pubtube-m4/probe.json` como root con modo 0600 y las claves `client_id` y `client_secret`. Usar un cliente de servicio dedicado ya registrado en `AUTH_CLIENTS` de M3. El CD obtiene un JWT de corta duración en `/api/auth/token` por TLS y pasa credenciales y JWT a curl por stdin. Las sondas autenticadas requieren HTTP 200 de `/api/content/health`, `/api/events/health` o `/api/publish/health`. M2 exige además el proceso consumidor y al menos un consumidor registrado para `q.m2.event_store` en el vhost predeterminado. Con el perfil opcional `saga` activo, M2 queda bloqueado para evitar mezclar versiones del mismo paquete.

Si GitHub limita las consultas, inyectar `PUBTUBE_GITHUB_TOKEN` con permisos de solo lectura mediante un `EnvironmentFile` de root con modo 0600 y un drop-in local de systemd. Cargar el mismo entorno al invocar el chequeo manual. Las imágenes de esta tabla usan acceso público a metadatos GHCR.

Crear `/var/lib/pubtube-m4/modules.json` como root con modo 0600, con solo los módulos aprobados. Ejemplo de forma para M3, donde se sustituye el valor de `baseline` por un SHA de CI revisado y se comprueba la revisión real de la base.

```json
{
  "m3": {
    "baseline": "SHA_COMPLETO_REVISADO",
    "alembic_heads": ["0006"]
  }
}
```

M1 y M2 usan únicamente la clave `baseline`. Registrar un SHA que respete el historial de la versión actual y cuyo esquema se haya contrastado con el entorno. El CD exige que el candidato descienda de ese SHA y que las huellas de los archivos controlados coincidan. Actualizar las aprobaciones mediante sustitución atómica bajo el bloqueo, con el timer detenido.

- **M1 y Drizzle.** Se comparan `src/db/`, `drizzle.config.ts` y el Dockerfile. En PostgreSQL se comparan los timestamps y SHA-256 de todos los SQL registrados por `drizzle.__drizzle_migrations` con el journal candidato. La publicación inspeccionada contiene `0000_initial_schema` y `0001_outbox_events`. Si hay historial ausente, scripts diferentes, drift de esquema o migraciones nuevas, revisar el plan SQL y probarlo sobre una restauración. Si permite ejecutar ambas versiones, aplicar el perfil manual `migrate` con el Dockerfile en el SHA revisado mediante un override temporal del contexto de build. Confirmar el historial antes de aprobar el SHA. El timer jamás selecciona ese perfil.
- **M2 y Event Store.** Se comparan el Dockerfile, `src/event_store.py` y `src/setup_rabbitmq.py`. El consumidor conserva su inicialización idempotente de tablas e índices y su provisión de colas. Un cambio en esos archivos requiere comprobar compatibilidad de tablas, índices y topología, y validar el arranque de ambas versiones contra una restauración. La API y el consumidor convergen a un mismo digest en una operación Compose con una sola decisión de rollback.
- **M3 y Alembic.** Se comparan las revisiones, el entorno Alembic, los modelos de persistencia y el Dockerfile. El CD exige que `public.alembic_version` coincida con los heads aprobados. El comando gestionado conserva Uvicorn y omite `alembic upgrade head`. La revisión `0006` crea un contador, rellena `publication.change_seq` y añade una restricción e índice. Si la VPS sigue en `0005`, medir bloqueos y duración del backfill sobre una restauración, probar la versión anterior con el esquema resultante y programar la aplicación manual desde la imagen candidata verificada. Registrar los heads efectivos después de validar. [Migración Alembic 0006 en M3](https://github.com/NahuelCatrileo/DPMod3-2026/blob/dev/alembic/versions/0006_publication_change_seq.py)

Si una migración impide el arranque o las operaciones de la versión de respaldo, conservar el módulo fuera del automatismo y coordinar una ventana con plan de recuperación de datos probado. El CD nunca ejecuta downgrades ni restaura bases automáticamente. Mantener controles de acceso y permisos de las bases existentes.

## Diagnóstico del preflight y reconciliación de M1

El journal de la VPS contiene las dos filas candidatas con los timestamps `1796421736181` y `1796869465829` y sus hashes exactos. También conserva las siguientes cinco filas, verificadas por timestamp y SHA-256 contra los archivos que preceden a la consolidación `c52b714`.

| Timestamp | Migración histórica | Origen y efecto |
| --- | --- | --- |
| `1788910536131` | `0000_amused_gauntlet` | `1120219` crea `videos` y su enum. |
| `1788930054206` | `0001_naive_patriot` | `1120219` agrega campos de carga multipart. |
| `1789751537840` | `0002_flawless_ma_gnuci` | `c295325` agrega tamaño y checksum. |
| `1790627651957` | `0003_us_a5_checksum_unico` | `f376ff4` agrega el checksum declarado y un índice único. |
| `1790801021640` | `0004_borradores_abandonados` | `d39c654` agrega `created_at`. |

Se restauraron localmente el esquema y las filas del journal del respaldo `db.dump` del preflight en PostgreSQL 16 desechable. Al comparar columnas, tipos, defaults, enums, índices y restricciones con una base creada a partir de las dos migraciones candidatas, el único delta detectado fue `videos.metadata jsonb NULL`. Una consulta de solo lectura confirmó que esa columna existe en la VPS y, al momento del chequeo, carecía de valores no nulos. Las cinco filas son trazabilidad heredada y esa columna es una divergencia física. El gate Drizzle sigue exigiendo igualdad exacta de todo el journal.

Para reconciliar conservando el historial, preparar una base nueva a partir del SHA candidato en una ventana aprobada. Mantener la base original, su columna heredada y sus siete registros intactos. Ensayar primero con una restauración completa autorizada:

1. Crear la base candidata aplicando sus dos migraciones en una base vacía. Copiar las columnas canónicas de `videos`, `metadata_versions` y `outbox_events` en ese orden, con listas de columnas explícitas. Conservar IDs, relaciones, estados y los eventos pendientes.
2. Comparar recuentos y contenido canónico, verificar el journal de cada base, preservar y revisar cualquier valor heredado de `videos.metadata`, y probar API, Garage y consumidor con fixtures. El ensayo realizado usó el esquema real restaurado y filas sintéticas para las tres tablas. Verificó la copia de los campos canónicos, la preservación de un valor de metadata en origen y los journals de siete y dos filas intactos.
3. Para un cambio real, detener escrituras y despacho del outbox en una ventana aprobada, comprobar los eventos en tránsito y repetir la copia y verificación con los datos finales. Acordar cómo conservar las escrituras nuevas antes de volver a la base original. Mantener M1 bajo WUD hasta autorizar esa operación. La comprobación exacta del journal permanece igual.

## Credencial dedicada de sonda

M3 lee `AUTH_CLIENTS` al iniciar y espera un objeto JSON `{client_id: {"secret_hash": "...", "role": "service"}}`. En la VPS se verificaron cero clientes activos, ausencia de `/etc/pubtube-m4/probe.json` y HTTP 401 anónimo para las tres rutas. La cuenta dedicada propuesta es `pubtube-cd-probe`, con rol `service`. [Contrato y generador de M3](https://github.com/NahuelCatrileo/DPMod3-2026/blob/dev/scripts/generar_cliente.py)

En una ventana autorizada, generar el secreto con `secrets.token_urlsafe(32)` y el hash con `app.services.client_credentials.hash_secret` del M3 revisado. Escribir el secreto directamente en un archivo temporal root:root con modo 0600 y renombrarlo atómicamente a `/etc/pubtube-m4/probe.json`. Incorporar solo el hash y el rol a la entrada `AUTH_CLIENTS` del env efectivo de M3, preservando los clientes existentes. Evitar pasar el secreto como argumento, imprimirlo o ejecutar el generador interactivo en un terminal con registro. El nuevo entorno requiere recrear M3 en esa ventana. Después, comprobar emisión del JWT y HTTP 200 de las tres rutas mediante las sondas del CD. En el ensayo aislado se probó Gateway por TLS con el emisor real de M3 y stubs de salud de M1 y M2, con respuestas 401 anónimo y 200 autenticado en cada ruta.

## Transferencia de cada módulo

1. Detener el timer y esperar a que termine el servicio. Guardar un dump `pg_dump -Fc` y verificar su TOC con `pg_restore -l` antes de cualquier migración. Para M3, además, identificar el ID del contenedor `pubtube-mod4-module3-api-1` y guardar su imagen bajo `pubtube-module3:local` si la etiqueta apunta a otra imagen. Se puede exportar con `docker image save` a almacenamiento restringido. Guardar también el Compose legado. Conservar los volúmenes de PostgreSQL, RabbitMQ y Garage.
2. Incorporar solo el bloque Compose del módulo que se transfiere y su entrada en `modules.json`. Ejecutar el chequeo bajo el mismo bloqueo.

   ```sh
   cd /opt/pubtube-mod4
   /usr/bin/flock -n /run/pubtube-m4-deploy.lock /usr/bin/python3 \
     /usr/local/lib/pubtube-m4/deploy.py --check --module m3
   ```

   Usar `m1` o `m2` cuando sus publicaciones estén corregidas. El mensaje `verified` debe mostrar el SHA y los digests esperados. Si falla, restaurar los bloques Compose y retirar la aprobación antes de reactivar el timer. Esta verificación puede hacerse manteniendo WUD activo.

3. En una ventana aprobada, para M1 o M2 detener únicamente WUD con `docker stop pubtube-mod4-wud-1`. Las etiquetas de los contenedores existentes son inmutables y cambiar el YAML por sí solo no desactiva su vigilancia. Ejecutar el comando del paso anterior sin `--check` para transferir solo ese módulo. La primera recreación aplica `wud.watch=false` en los servicios migrados. La transferencia de M3 no requiere detener WUD.
4. Confirmar los IDs, imágenes, etiquetas y la salud de los servicios recreados con `docker inspect` y las sondas con `--check --module`. En M2 deben verse el mismo digest y `wud.watch=false` en ambos servicios. Tras completar M1 o M2, reanudar WUD con `docker start pubtube-mod4-wud-1` para los servicios que aún controla. Reactivar el timer. Si el traspaso se queda a medias, resolver la transacción pendiente y confirmar las etiquetas antes de reanudar ambos controladores.

## Diagnóstico y reversión

- `journalctl -u pubtube-m4-deploy.service -n 100` muestra candidatos, digests, salud y bloqueos. Usar `docker compose ps` con los archivos efectivos para confirmar que todo sigue en ejecución. `--check --module m1` o el módulo correspondiente permite comprobar otra vez sin recrear contenedores.
- El CD conserva los siete últimos dumps verificados por módulo. M4 mantiene `/var/lib/pubtube-m4/backups/`, `previous.json`, `pending.json` y `failed.json`. M1, M2 y M3 usan sus propios subdirectorios. Los cambios de imágenes de todos los módulos se fusionan en un solo `images.json`. Conservar los tags locales `pubtube-rollback/*` durante la ventana de reversión y evitar la limpieza de imágenes previas.
- Un fallo durante el cambio restaura solo los servicios de ese módulo y pone el SHA en cuarentena. Una interrupción anterior al registro de éxito se recupera en el siguiente ciclo aunque GitHub esté inaccesible. Si no se puede restaurar la imagen exacta, el journal persiste y cada ciclo vuelve a intentar la recuperación. Recuperar la imagen del respaldo local antes de reintentar. Archivar `failed.json` únicamente tras corregir la causa y detener el timer; el bloqueo contra revisiones antiguas se mantiene mediante `deployed.json`.
- Para una reversión manual de imágenes, detener el timer, esperar a que termine la unidad y confirmar que no hay `pending.json`. Revisar `previous.json` del módulo y sus IDs. Copiarlo a `pending.json` con modo 0600 y ejecutar el desplegador sin `--check` con `--module` y `flock`. Mantener el módulo pausado hasta disponer de un SHA compatible. Para M4 mantener parado el timer hasta poder reanudarlo.
- Para volver a la configuración legacy de M3, retirar su entrada de `modules.json` y retirar solamente `services.module3-api` de `images.json`, con respaldo y bajo el bloqueo. Confirmar que `pubtube-module3:local` es la imagen guardada y que la base es compatible con ella. Añadir `docker-compose.module3-local.override.yml` al final de la cadena habitual de archivos y ejecutar `config --quiet`. Luego ejecutar con esa cadena `up -d --no-deps --no-build --pull never --wait module3-api`. El override recupera el comando anterior, incluido Alembic. Usarlo solo con el esquema ya validado para la imagen local. Mantener el override como último archivo mientras se opere en ese modo.
- El rollback de imágenes conserva los volúmenes y los datos escritos. Si se necesita restaurar una base, detener primero sus escritores, preservar el estado actual y seguir el plan de recuperación probado en otra base. Evitar `down`, `down -v`, `--renew-anon-volumes` y borrados de volúmenes como parte de esta operación.
