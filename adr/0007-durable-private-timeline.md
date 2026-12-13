# ADR 0007: Durable private timeline in PostgreSQL

- **Estado:** Propuesto para revisión; implementación en PR separado, sin despliegue.
- **Fecha:** 2026-12-13.

## Contexto

El Gateway mantiene replay SSE en memoria, que se pierde al reiniciar y no sirve entre réplicas. Los eventos actuales de M1/M3 no identifican al propietario autorizado. Distribuirlos por `correlationId` o por un `ownerId` no verificado expondría información privada.

## Decisión

Preparar un adaptador PostgreSQL de timeline en la base persistente de M4, con idempotencia por `eventId`, secuencia durable, consultas y cursor vinculados al propietario autenticado. La persistencia ocurre antes del ACK del consumidor. Un `ContractOwnerEventAccessPolicy` explícito solo reconoce emisores configurados y `payload.ownerId`; se mantiene deshabilitado por defecto y el consumidor RabbitMQ falla al arrancar si no hay almacenamiento y política configurados. Mensajes sin propietario verificable no se persisten ni distribuyen y generan log de advertencia. Ningún token, URL pública o `correlationId` concede propiedad.

## Consecuencias

- La recuperación después de reinicios y el aislamiento pueden probarse con PostgreSQL efímera y fixtures contractuales.
- Debe habilitarse únicamente cuando cada emisor derive `ownerId` de identidad autenticada, se acuerde el contrato con M2 y las redes/credenciales estén disponibles.
- El modo actual DEV permanece sin cambios; las migraciones de timeline aún no se aplican.
- La identidad externa, reconciliación histórica del Event Store y verificación E2E siguen bloqueadas por M1/M2/M3.
