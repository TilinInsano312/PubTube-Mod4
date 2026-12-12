# Resultados de pruebas — revisión parcial

- **VERIFICADO LOCALMENTE**: imagen existente `python:3.12-slim`, contenedor efímero limitado a 1 CPU y 1 GiB, checkout montado solo lectura. `pip install -r gateway/requirements-dev.txt -r dashboard-api/requirements-dev.txt -r notifications-service/requirements-dev.txt`; `PYTHONDONTWRITEBYTECODE=1 pytest -q -p no:cacheprovider`. Resultado: 207 aprobadas, 1 omitida, 1 advertencia; las pruebas de proxy usan dobles y no prueban integración con M1 real. La prueba omitida no cuenta como aprobada.
- **VERIFICADO EN DEV**: GET `/api/health` HTTP 200; GET `/api/dashboard` sin autenticación HTTP 401. Se ejecutaron solicitudes de solo lectura en localhost; no se usaron credenciales ni datos personales.
- **PENDIENTE**: dashboard autenticado, PostgreSQL y RabbitMQ desechables, reconexión, autorización entre usuarios y todos los escenarios E2E reales. No se han medido cobertura, CI ni imagen GHCR de esta rama.

Referencias y entorno en [diagnóstico](00_DIAGNOSTICO_INICIAL_VPS.md). `python3 -m pytest` en el host no pudo ejecutarse porque pytest no está instalado; no se modificó el Python del sistema.
