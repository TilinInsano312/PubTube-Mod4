# Checklist de despliegue y validación

## Local

- [ ] Suite completa con servicios desechables, sin pruebas omitidas ocultas.
- [ ] Probar dos usuarios, token de servicio, replay y eventos sin propietario.
- [ ] Validar contratos de eventos con equipos propietarios y revisar retry/DLQ.

## CI/CD

- [ ] PR aprobado contra develop y checks verdes en el último commit.
- [ ] Confirmar publicación GHCR y etiqueta OCI de revisión del commit integrado.
- [ ] Confirmar WUD solo tras verificar compatibilidad y configuración aprobada.

## Infraestructura

- [ ] Respaldar configuración afectada y registrar digest de rollback.
- [ ] Validar redes privadas, permisos AMQP y cola independiente sin alterar colas existentes.
- [ ] Migraciones probadas sobre base desechable; preservar volúmenes DEV.

## Gateway y E2E

- [ ] Confirmar imagen, digest y revisión efectivamente desplegados.
- [ ] Ejecutar health y smoke de solo lectura con `scripts/e2e/run_e2e.py`.
- [ ] Completar los diez escenarios E2E con datos de prueba autorizados y simulación oficial.
- [ ] Verificar aislamiento, persistencia, reconexión y correlación.

El runner también ofrece `auth-write` y `workflow-write`, publicados en PR #25. Cualquier modo de escritura exige `E2E_TARGET_ENV=dev`, una coincidencia exacta entre `E2E_CONFIRM_BASE_URL` y `E2E_BASE_URL`, confirmación de cuenta de prueba y credenciales entregadas por canal seguro. El flujo de contenido exige además confirmación de workflow, publisher mode `mock` reportado por el endpoint real de M3, y almacenamiento prefirmado alcanzable. Los datos quedan persistidos porque no existe cleanup soportado. **No ejecutar en DEV hasta que M1 esté saludable y se cumplan las precondiciones;** los smoke actuales son solo lectura.

## Frontend y evidencia

- [ ] Corregir discrepancias identificadas en matriz UI; validar CORS, cookies y sesión.
- [ ] Capturar resultados sin secretos, identificando entorno, SHA y fecha.
- [ ] Ensayar guion y contingencia sin atribuir datos simulados a DEV.

## Actualización 2026-12-12: despliegue DEV

El PR #21 se integró en `eb2648b`; los tres servicios M4 ahora ejecutan esa revisión con healthchecks saludables. La evidencia y las diferencias temporales de Compose están en [validación posterior](11_VALIDACION_POST_DESPLIEGUE.md). El flujo E2E de negocio sigue PENDIENTE.
