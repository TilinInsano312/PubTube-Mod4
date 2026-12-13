# Dependencias entre equipos — revisión inicial

Estas solicitudes se basan en las ramas y SHA de [diagnóstico](00_DIAGNOSTICO_INICIAL_VPS.md); no prueban la versión efectivamente desplegada. Las tareas propias de M4 (consumidor, aislamiento y conexión al broker) siguen pendientes y no se atribuyen a otros equipos.

## M1-01 — P0, US-D4 y US-D2: publicar eventos reales

**Estado: BLOQUEADO POR DEPENDENCIA EXTERNA.** En `src/infrastructure/messaging/message-broker.service.ts`, M1 utiliza EventEmitter en proceso. Solicitar publicación durable en `pubtube.events` para operaciones de carga y metadatos mediante los contratos acordados; incluir `eventId`, `correlationId`, `contentId`, identidad autorizada y versión del contrato. Acordar semántica de reintentos/idempotencia con M2. Aceptación: operación de prueba identificable produce un único evento observable en broker y Event Store, con trazabilidad, sin exponer datos ajenos. Sin ello no puede demostrarse M1 → M2 → M4. Alternativa: demo explícitamente simulada, sin presentarla como integración.

Mensaje: «Equipo M1: necesitamos que la carga y actualización de metadatos publiquen eventos reales en RabbitMQ con eventId, correlationId e identidad autorizada; su implementación actual usa EventEmitter local. Coordinemos contrato y prueba E2E en DEV».

## M2-01 — P0, US-D2: contrato de solicitud y topología

**Estado: BLOQUEADO POR DEPENDENCIA EXTERNA** para la atribución segura. `src/saga.py` emite `m2.notify.requested` con `contentId` y `publication`, sin destinatario; `src/setup_rabbitmq.py` no enlaza esa routing key a `q.m4.experience`. Solicitar contrato versionado con identificador estable del hecho y destinatario autorizado procedente del evento original, y acordar cola independiente de M4 con retry/DLQ compatible. Aceptación: evento verificable por usuario, duplicados idempotentes y recuperación tras reinicio; no asignar usuarios arbitrarios. La conexión y el consumidor de M4 son responsabilidad M4.

Mensaje: «Equipo M2: necesitamos acordar `m2.notify.requested` con identificador estable y destinatario autorizado, y la topología retry/DLQ para una cola independiente de notificaciones M4. La solicitud actual no identifica destinatario».

## M3-01 — P0, US-D5, US-D2 y US-D4: identidad y publicación

**Estado: BLOQUEADO POR DEPENDENCIA EXTERNA.** `app/infra/events/envelope.py` y `app/infra/events/routing.py`: las routing keys son `m3.publish.*`, el `type` es `publish.*`, y los payloads revisados carecen de propietario y `publishId`. Solicitar un contrato confiable, versionado, que incluya `publishId`, `contentId`, propietario/canal autorizado, estado, fecha de ocurrencia, versión/orden y correlationId en cada transición, incluidas reprogramaciones. Aceptación: dos publicaciones del mismo contenido y dos usuarios distintos pueden proyectarse y aislarse correctamente, incluso con duplicados y entrega fuera de orden. Acordar además recuperación histórica o listado autorizado y paginado por usuario; los routers inspeccionados no exponen ese listado. M4 no debe consultar la base de M3.

Mensaje: «Equipo M3: necesitamos `publishId` y propietario/canal autorizado en cada evento de publicación, más un mecanismo autorizado para recuperar/listar publicaciones históricas. Sin esos datos no podemos garantizar dashboard ni notificaciones aisladas por usuario».

## Frontend y cambios posteriores

M1 debe confirmar la compatibilidad de autenticación y los contratos de URLs prefirmadas en el entorno integrado; M3 debe confirmar el flujo de cookies/CSRF y modo oficial de simulación. M2 debe acordar replay y límites de reintento. Son solicitudes pendientes de validación conjunta, no afirmaciones de defecto en DEV. No se recomienda activar SSE real hasta resolver el aislamiento propio de M4.

## Revisión remota posterior a la integración de M4

Consulta de referencias `git ls-remote` el 2026-12-12 UTC, sin modificar los repositorios de los otros equipos:

| Equipo | Rama consultada | SHA remoto | Diferencia respecto al diagnóstico |
|---|---|---|---|
| M1 | develop | `bf24516e23c6b980368f926353b1b623a48b70b4` | Sin cambio |
| M2 | develop | `7c89b8ef2ea4262e56f84a5b0657a760d15d4b52` | Sin cambio |
| M3 | dev, solo consulta | `07d13c6c9643f4c998987ebde63f57e3b07b5ac7` | Sin cambio |

Las referencias anteriores son idénticas a los commits auditados. En consecuencia no hay evidencia de resolución de M1-01, M2-01 o M3-01 en esas ramas. Esto no prueba la versión desplegada ni descarta trabajo en otras ramas.

**Indispensable para la demostración integrada:** emisión real y trazable M1 → broker; propiedad y `publishId` confiables de M3; destinatario y topología de notificaciones acordados con M2. Los eventos de M3 revisados `publish.scheduled`, `publish.completed` y `publish.failed` incluyen respectivamente `{contentId,scheduleAt,timezone}`, `{contentId,youtubeVideoId,publishedAt}` y `{contentId,errorCode,attempt,reason}`; no permiten asociar de forma segura una publicación a un usuario. `src/saga.py` de M2 genera `m2.notify.requested` sin destinatario, y la topología de `src/setup_rabbitmq.py` no incluye esa routing key en `q.m4.experience`. Su cola principal deriva rechazos al exchange de retry: no asumir que `reject(requeue=false)` envía directamente a DLQ. Acordar cola independiente y sus rutas con M2.

**Necesario para frontend:** verificar JWT, cookies HttpOnly, origen permitido, `X-CSRF-Protection` en refresh/logout, CORS y URLs prefirmadas de carga; confirmar con M3 modo de simulación oficial antes de cualquier escritura de publicación. **Mejoras posteriores:** estrategia de replay durable, reconciliación y versiones del contrato entre equipos.

**Responsabilidad propia M4:** conectar y verificar componentes de forma segura, aislar usuarios y completar timeline/push, sincronización del dashboard y pruebas E2E. La existencia de interfaces o fixtures en M4 no implica que las dependencias externas estén resueltas. No existen dependencias externas verificadas como resueltas en esta consulta; la integración de M4 en develop resuelve una condición propia de M4, no cambia los contratos de M1/M2/M3.
