# Arquitectura e integración

Estado: **VERIFICADO EN DEV** para contenedores y redes de la fotografía inicial; flujos punteados son **PENDIENTE**.

```mermaid
flowchart LR
 UI[Frontend] --> G[Gateway M4]
 G --> M1[M1 Contenido]
 G --> M2[M2 Eventos]
 G --> M3[M3 Auth y publicación]
 G --> N[M4 Notificaciones]
 G -. fuente ausente en DEV .-> D[M4 Dashboard]
 M2 --> R[(RabbitMQ privado)]
 R --> E[M2 Event Store]
 R -. conexión y propiedad pendientes .-> G
 R -. consumidor y contrato pendientes .-> N
 D -. proyección inactiva .-> P[(PostgreSQL M4)]
 N --> P
```

La autenticación pasa por Gateway hacia M3; cookies y Bearer requieren validación real conjunta. El flujo propuesto de publicación es M1 → M3 → RabbitMQ → M2/M4; no está comprobado de extremo a extremo. `pubtube.events` es topic; `q.m2.event_store` tenía un consumidor y `q.m4.experience` ninguno en la fotografía. En PR #27 se implementó una proyección PostgreSQL durable para timeline, cursor owner-scoped y persistencia antes del ACK, con un adaptador de propietario explícito desactivado por defecto. No se ha integrado ni desplegado; eventos de M1/M3 todavía no tienen propietario verificable. El timeline de DEV y el flujo real permanecen bloqueados. Ver ADR 0007 y diagnóstico para detalle.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
