# Guion de Sprint Review — propuesta condicionada (10 minutos)

La demostración integral está **PENDIENTE**. Ejecutar solamente pasos previamente verificados en la versión desplegada; no presentar fixtures o publicación simulada como eventos reales.

1. (1 min) Mostrar arquitectura de cuatro módulos y explicar responsabilidades y dependencias usando `08_ARQUITECTURA_E_INTEGRACION.md`.
2. (1 min) En la VPS DEV ejecutar `curl -i http://127.0.0.1:8000/api/health`: resultado observado 200. No mostrar variables privadas.
3. (1 min) Mostrar el estado del PR y sus checks. Explicar que un PR aprobado no equivale a despliegue.
4. (1 min) Mostrar autenticación solo si hay cuenta de prueba autorizada y flujo verificado; evitar mostrar JWT. Si no existe, indicar pendiente.
5. (1 min) Mostrar un resumen de topología RabbitMQ sin datos: exchange, colas y consumidores. No purgar ni publicar mensajes de demostración en la infraestructura compartida sin plan acordado.
6. (2 min) Dashboard, notificaciones y timeline: mostrar avances locales y estado de bloqueo. No afirmar que muestran datos reales hasta validar despliegue y aislamiento.
7. (1 min) Mostrar métricas y trazas de una operación no destructiva si están disponibles, ocultando secretos y datos personales.
8. (1 min) Presentar los resultados de pruebas, diferenciando dobles de PostgreSQL/RabbitMQ desechables y DEV.
9. (1 min) Explicar dependencias M1/M2/M3 y siguientes pasos con `03_DEPENDENCIAS_OTROS_MODULOS.md`.

Contingencia: si falla un servicio, mostrar únicamente los resultados fechados y explicar que el flujo no se demostró. La publicación simulada de M3 debe rotularse expresamente como simulada y habilitarse solo con el mecanismo oficial validado.

Existe en PR #25 un runner `workflow-write` protegido por confirmaciones DEV/base URL, cuenta de prueba y comprobación de `publisherMode=mock` en M3. No forma parte de la demostración en vivo: no se ejecutó en DEV, el servicio M1 estaba reiniciándose y las escrituras dejan contenido/publicaciones persistentes sin operación de borrado confirmada.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
