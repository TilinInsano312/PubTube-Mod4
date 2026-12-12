# ADR-0011: proyección autorizada para dashboard, desactivada

Estado: propuesta implementada parcialmente, no conectada. No habilitar en DEV hasta acordar el contrato y la recuperación histórica.

## Contexto

M3 no provee en los eventos revisados un identificador estable de publicación ni un propietario verificable. Consultar la base de datos de M3 no está permitido. Un conteo basado en eventos incompletos o en una proyección recién creada puede aparentar incorrectamente que no hay publicaciones.

## Decisión

M4 dispondrá de un repositorio PostgreSQL interno para proyectar cambios autenticados y versionados. Su interfaz exige `event_id`, `publication_id`, `content_id`, `owner_id`, estado, fecha programada, fecha de actualización y versión monotónica por publicación; opcionalmente fecha de publicación. El adaptador de eventos futuro debe autenticar procedencia y verificar propietario antes de invocar el repositorio; `correlationId` no otorga autorización. El repositorio deduplica por evento, impide cambiar de propietario y descarta eventos de versión menor o igual, en transacciones. Las consultas exigen propietario y admiten fechas, estado y paginación.

Este es un contrato interno propuesto, no el EventEnvelope vigente de M3. La migración es explícita y el repositorio no se enlaza al arranque ni al endpoint: el dashboard debe seguir informando indisponibilidad hasta que exista una fuente real autorizada y se conozca el estado de reconciliación. El mecanismo de replay/reconciliación, consumidor, checkpoint y estado de sincronización quedan pendientes. El commit de la proyección debe preceder al ACK del broker.

## Consecuencias

El almacenamiento sobrevive reinicios de PostgreSQL y permite aislar consultas por propietario si la identidad entrante fue validada. La versión monotónica debe ser entregada por una fuente confiable; ordenar por reloj no es suficiente. No se garantiza completitud histórica ni se afirma integración de M3 por el mero uso del repositorio. Las pruebas con PostgreSQL desechable y fixtures prueban M4, no los módulos externos.
