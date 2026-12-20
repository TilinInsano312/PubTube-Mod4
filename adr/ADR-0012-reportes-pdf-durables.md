# ADR-0012: reportes PDF durables dentro de Dashboard API

Estado: propuesta implementada localmente; integración externa pendiente.

## Contexto

US-D9 requiere exportación PDF, horarios e historial. Dashboard API ya tiene acceso autorizado a conteos de M3 y una proyección PostgreSQL para detalle, pero esta última no se conecta aún a una fuente productiva. Notifications dispone de SMTP y adjuntos; el PR #46 de entregas persistentes sigue abierto. M3 no provee un contrato productivo para autorizar trabajos programados de M4 para un usuario arbitrario.

## Decisión

Dashboard API mantiene generación y persistencia de reportes en tablas propias M4. `REPORTS_DATABASE_URL` se separa de `DASHBOARD_DATABASE_URL` para permitir horarios mientras el Dashboard consulta M3 por HTTP sin habilitar la proyección incompleta. Se usa ReportLab con fuente local y límites. El scheduler reclama slots con `FOR UPDATE SKIP LOCKED` y unicidad por horario/fecha. Sin una autorización vigente y verificable del propietario, el slot se registra `blocked`; no se genera un JWT de usuario ni se usa un token de servicio genérico. El PDF manual usa la identidad de la solicitud. La entrega de correo se expresa mediante un puerto estrecho y se integra con Notifications una vez exista resolución autorizada de destinatarios y soporte de adjuntos en #46.

## Consecuencias

La exportación de conteos produce un documento identificado como resumido. El detalle requiere sincronización por propietario y responde 503 si falta. Las programaciones sobreviven reinicios y no duplican el mismo slot en workers concurrentes, pero no producen PDF automático en producción hasta acordar autorización M3. La entrega SMTP no tiene garantía de exactamente una vez. El límite de exportación sincrónica responde 422; un flujo asíncrono para documentos mayores sigue pendiente.
