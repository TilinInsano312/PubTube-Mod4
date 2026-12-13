# Resultados de pruebas — revisión parcial

- **VERIFICADO LOCALMENTE**: imagen existente `python:3.12-slim`, contenedor efímero limitado a 1 CPU y 1 GiB, checkout montado solo lectura. `pip install -r gateway/requirements-dev.txt -r dashboard-api/requirements-dev.txt -r notifications-service/requirements-dev.txt`; `PYTHONDONTWRITEBYTECODE=1 pytest -q -p no:cacheprovider`. Resultado: 207 aprobadas, 1 omitida, 1 advertencia; las pruebas de proxy usan dobles y no prueban integración con M1 real. La prueba omitida no cuenta como aprobada.
- **VERIFICADO EN DEV**: GET `/api/health` HTTP 200; GET `/api/dashboard` sin autenticación HTTP 401. Se ejecutaron solicitudes de solo lectura en localhost; no se usaron credenciales ni datos personales.
- **PENDIENTE**: dashboard autenticado, PostgreSQL y RabbitMQ desechables, reconexión, autorización entre usuarios y todos los escenarios E2E reales. No se han medido cobertura, CI ni imagen GHCR de esta rama.

Referencias y entorno en [diagnóstico](00_DIAGNOSTICO_INICIAL_VPS.md). `python3 -m pytest` en el host no pudo ejecutarse porque pytest no está instalado; no se modificó el Python del sistema.

## Segunda iteración

- **VERIFICADO EN INTEGRACIÓN:** suite en contenedor Python 3.12 limitado, contra PostgreSQL 16 y RabbitMQ 4 exclusivamente desechables, aislados del entorno DEV y con almacenamiento temporal. Resultado: **216 aprobadas, ninguna omitida, una advertencia**. Se usaron fixtures de eventos y políticas, por lo que no valida integración con M1/M2/M3. Incluye notificaciones, proyección y consumidor de Gateway. La ejecución final incluye además el consumidor opcional de notificaciones con RabbitMQ y PostgreSQL reales desechables: persistencia, duplicado y envío a DLQ de mensaje inválido. La reconexión tras reiniciar el broker sigue pendiente.
- `ruff check --no-cache --select E4,E7,E9,F` sobre servicios y pruebas: aprobado. La primera ejecución sin `--no-cache` falló porque el checkout se montó solo lectura; no fue un fallo de código.
- `docker compose ... config --quiet` pasó en los dos Compose con placeholders no sensibles y perfil saga, sin aplicar configuración a DEV.
- Smoke `E2E_REPORT_DIR=/tmp/pubtube-e2e python3 scripts/e2e/run_e2e.py`: 2/2 verificaciones de solo lectura aprobadas. Los escenarios de escritura y perfil no se realizaron.
- PR #21: cinco checks de CI aprobados; publicación GHCR omitida al tratarse de un PR no integrado.

- **VERIFICADO LOCALMENTE:** prueba específica de CORS: 1 aprobada, incluyendo preflight permitido, origen denegado y respuesta 401 con CORS. El origen real de frontend no ha sido validado en DEV.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.

## Actualización 2026-12-13 — PRs de continuación

- **VERIFICADO EN CI**: PR #24 (dashboard): gateway/dashboard, pruebas de servicios y PostgreSQL, Compose y build aprobados. PR #25 (E2E/RabbitMQ): suite gateway/dashboard/notificaciones y build Compose aprobados; sus pruebas de reinicio del broker se ejecutaron en infraestructura desechable según la evidencia de esa rama, no contra DEV. PR #26: CI #49050445729 aprobó Gateway, Dashboard, Notifications, integración y Compose. La matriz de Notifications ya configura PostgreSQL efímera con la base `m4_isolated_test`; incluye migraciones y prueba real de cursor durable, replay tras recrear el repositorio y rechazo de cursor ajeno. La publicación GHCR se omite en workflows de Pull Request.
- **VERIFICADO LOCALMENTE**: validación sintáctica Python (`py_compile`) de las pruebas de integración nuevas y parsing JSON de OpenAPI; `git diff --check` pasó. No se pudo ejecutar pytest en el Python del host porque no tiene pytest. No se atribuye esa ejecución local como prueba funcional.
- **VERIFICADO EN DEV, revalidación de solo lectura**: los tres servicios M4 siguen healthy con OCI revision `eb2648b2c7b5dbfaf4a1bf466e07f024dac1cb41`; health/OpenAPI 200, rutas privadas sin JWT 401. M1 aparecía reiniciándose y no fue intervenido.
- Los cambios de PR #22 y PR #26 no forman parte de `develop` ni del despliegue. Ninguno de los checks de CI valida el flujo de negocio real con M1/M2/M3.
- **VERIFICADO EN INTEGRACIÓN AISLADA, rama PR #27**: PostgreSQL 16/RabbitMQ 4 en red Docker temporal exclusiva, límites de CPU/RAM y repositorio montado solo lectura. Gateway completo: 146 aprobadas contra PostgreSQL desechable; conjunto focalizado timeline/eventos: 22 aprobadas contra RabbitMQ y PostgreSQL desechables, incluyendo persistencia, deduplicado, replay/cursor tras recrear repositorio, rechazo de propietario no verificable y recepción real desde RabbitMQ. Ninguna prueba conectó a servicios compartidos. `ruff --no-cache --select E4,E7,E9,F`, `py_compile` y `git diff --check` aprobados. Una primera ejecución detectó un parámetro SQL sin tipo; se corrigió y repitieron las pruebas afectadas exitosamente.
- Estos resultados son fixtures contractuales de M4 en infraestructura desechable; **no son integración real con M1, M2 o M3**, no están en `develop` y no prueban despliegue.
- La prueba aislada del consumidor de notificaciones con RabbitMQ 4 + PostgreSQL también pasó (1/1). La primera ejecución de CI del PR #27 detectó una incompatibilidad del fixture con la política de RabbitMQ 4 y un import sobrante; ambos se corrigieron. CI #49052648872 confirmó posteriormente los cinco jobs de código, integración y Compose aprobados; la publicación GHCR se omite en PR.
- **VERIFICADO LOCALMENTE**: PR #25 E2E en modo lectura contra el Gateway DEV 2/2, gates de seguridad de `workflow-write` 2/2 y `py_compile` de la suite actualizada. El flujo con escrituras no se ejecutó en DEV por M1 reiniciándose y falta de credenciales/capacidad de almacenamiento confirmada.
- **VERIFICADO EN CI**: PR #27 con commit `8360c06` aprobó los cinco jobs de código, integración y Compose (ejecución #49052648872); publicación GHCR omitida por ser PR.
- El nuevo commit del PR #25 añadió las confirmaciones explícitas de entorno DEV/base URL; la prueba fixture existente de autenticación fue adaptada y pasó localmente (1/1), junto con los gates del runner (2/2). CI #49053517728 terminó con los cinco jobs de código, integración y Compose aprobados; publicación GHCR omitida por ser PR.
- Reejecución 2026-12-13 02:02 UTC desde la rama E2E: gates de seguridad 2/2, smoke de solo lectura contra Gateway DEV 2/2 (health 200 y dashboard sin JWT 401), y `py_compile` aprobado. Perfil autenticado se omitió por ausencia de token; no hubo escrituras. En esa misma revalidación, M4 seguía healthy en SHA OCI `eb2648b2...`, health/OpenAPI 200 y dashboard/notificaciones sin JWT 401; M1 estaba reiniciándose.
