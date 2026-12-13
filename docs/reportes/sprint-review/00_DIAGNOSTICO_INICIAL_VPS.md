# Diagnóstico inicial de la VPS DEV

Fecha: 2026-12-12 UTC. Estado: VERIFICADO EN DEV para observaciones directas; las comparaciones de código quedan sujetas a las limitaciones indicadas.

## Alcance y seguridad

Inspección de solo lectura de Docker, redes, colas y logs recientes; no se reiniciaron servicios, alteraron colas ni escribieron datos. El repositorio de trabajo original `/home/ubuntu/PubTube-Mod4` tiene cambios previos sin confirmar, conservados intactos. El directorio de despliegue real, según las etiquetas Compose de los contenedores, es `/opt/pubtube-mod4`, con `/opt/pubtube-mod4/docker-compose.prod.yml`; no es un repositorio Git. El trabajo separado está en `/home/ubuntu/PubTube-Mod4-review`, rama `codex/sprint-review-diagnostico`, basada en `origin/develop`.

## Referencias

- M4 develop remoto: `5d0a6c12e778a3c5f23df9bcfcdea5ec5e00f21d`. El checkout original tenía `c1a4da3` y cambios locales previos.
- M1 develop: `bf24516e23c6b980368f926353b1b623a48b70b4`.
- M2 develop: `7c89b8ef2ea4262e56f84a5b0657a760d15d4b52`.
- M3 dev, consulta únicamente: `07d13c6c9643f4c998987ebde63f57e3b07b5ac7`.
- También existe `/home/ubuntu/PubTube-ui`. Los otros módulos se consultaron mediante clones separados en `/tmp`.

## Contenedores e imágenes

Gateway `pubtube-gateway:dashboard-private`, M3 `pubtube-module3:local`, M1 y M2 imágenes GHCR `develop`, notificaciones GHCR `notifications-develop`; PostgreSQL 16-alpine por módulo, RabbitMQ 4-management, Garage, OpenTelemetry Collector, Jaeger, Prometheus, Dozzle, proxy de socket y WUD 9. Todos los servicios con healthcheck observado estaban healthy; event-store, telemetría y Dozzle estaban activos sin healthcheck visible. No hay dashboard-api independiente en los contenedores observados. Existe además un contenedor ajeno `ambienta-rag`.

Las imágenes de Gateway y M3 son locales y las etiquetas de los contenedores inspeccionados no proporcionan revisión OCI. Por tanto no es posible identificar su commit ni afirmar equivalencia con develop. Las etiquetas GHCR mutables tampoco prueban qué commit está desplegado. No se ha hecho pull ni recreación.

## Redes, RabbitMQ y configuración efectiva

RabbitMQ solo está en `pubtube-mod4_module2-internal`; Gateway está en `pubtube-mod4_module4-internal` y `pubtube-network`, sin red compartida con el broker. M3 está en su red interna y `pubtube-network`; notificaciones solo en la red interna de M4. La resolución de `rabbitmq` desde Gateway no devolvió dirección. No se observó puerto publicado de RabbitMQ.

Exchange `pubtube.events` tipo topic durable, exchanges de retry y DLQ. `q.m2.event_store` tiene un consumidor; `q.m4.experience`, `q.m2.saga`, `q.m1.content` y `q.m3.publish` tienen cero. Se observaron cero mensajes en las colas listadas. `q.m4.experience` está enlazada a `m1.video.uploaded`, `m1.metadata.updated`, `m3.publish.scheduled`, `m3.publish.completed`, `m3.publish.failed` y `m4.team.notified`; no a `m2.notify.requested`. No se consumieron ni purgaron mensajes.

En el Gateway desplegado `GATEWAY_PUBLIC_TEST_ROUTES=false`; `EVENTS_SOURCE`, parámetros RabbitMQ inspeccionados y routing keys no están definidos en su entorno. No se consultaron ni registraron valores secretos. Los últimos logs de Gateway muestran health y métricas HTTP 200; notificaciones indica arranque normal. Estos indicadores no prueban el flujo funcional.

WUD existe y la configuración versionada prevé vigilancia por etiquetas y trigger Docker Compose cada cinco minutos. La etiqueta efectiva del Gateway indica `wud.watch=false`, por lo que no se puede afirmar su actualización automática. Se requiere comprobar el estado de cada imagen y el pipeline tras integrar cambios.

## Recursos y restricciones

2 CPU, 11 GiB RAM, aproximadamente 5,1 GiB disponibles, swap de 4 GiB y 166 GiB disponibles en disco al momento de inspección. Evitar una segunda copia completa de microservicios. No se inspeccionaron datos de usuario ni se ejecutaron pruebas destructivas.

## Hallazgos iniciales

- P0: M4 no tiene consumidor activo de la cola de experiencia y carece de conectividad al broker.
- P0: SSE en el código revisado no filtra por propietario; conectar datos reales sin resolver autorización presenta riesgo de aislamiento.
- P0 EXTERNO: M1 revisado emite eventos en proceso; M3 no incluye propietario ni identificador de publicación en los eventos inspeccionados.
- P1: dashboard y notificaciones requieren comprobación de flujo real; health no demuestra sus capacidades.
- P1: versión desplegada frente a develop no demostrable con las etiquetas disponibles.

Los hallazgos de código requieren verificación sobre la revisión exacta indicada. Esta fotografía no implica que los datos o la configuración permanezcan constantes después de su captura.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.

## Revisión de ramas externas 2026-12-13

M1 `develop` avanzó a `e2f100373156cbc9ba1c5af878c0c86de0300ce2`: introduce outbox transaccional y publicación RabbitMQ para eventos M1, por lo que el hallazgo inicial de EventEmitter ya no describe el código remoto actual. Los schemas revisados siguen sin identidad del propietario. El servicio M1 activo apareció `unhealthy` a las 01:56 UTC y `Restarting (1)` a las 01:58 UTC del 2026-12-13, así que el cambio remoto no está verificado en DEV. M2 `develop` (`7c89b8ef2ea4262e56f84a5b0657a760d15d4b52`) y M3 `dev` (`07d13c6c9643f4c998987ebde63f57e3b07b5ac7`) permanecen en las revisiones señaladas en el diagnóstico; no se encontró rama `develop` de M3.
