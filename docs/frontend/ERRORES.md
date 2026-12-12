# Errores y recuperación

El Gateway no uniformiza todavía todos los sobres: la autenticación puede responder `{"detail":"Invalid authentication credentials"}` y algunas rutas de M4 responden `{"status":"error","code":"DASHBOARD_UNAVAILABLE","message":"..."}`. Los proxies pueden propagar otro cuerpo del módulo de destino. No depender de una sola forma; usar HTTP status y tratar `code`, `message` y `detail` como opcionales.

| HTTP | Interpretación / acción |
|---|---|
| 401 | Credencial ausente, inválida o expirada; intentar refresh como máximo una vez cuando corresponda; si falla, pedir login |
| 403 | Autenticado sin permiso, identidad de usuario inválida o CSRF/origen rechazado; no reintentar automáticamente con las mismas condiciones |
| 404 | Recurso no encontrado o deliberadamente no revelado; no inferir propiedad ajena |
| 409 | Conflicto de operación; presentar detalle seguro del servicio propietario |
| 422 | Entrada o fechas inválidas; corregir datos antes de reintentar |
| 429 | Límite de solicitudes; respetar `Retry-After` si está presente |
| 500 | Error interno; mostrar mensaje genérico y conservar correlationId para soporte |
| 502 | Destino no accesible o configuración inválida del proxy; reintentar solo si es seguro |
| 503 | Funcionalidad o dependencia temporalmente no disponible; no sustituir datos por ceros simulados |
| 504 | Timeout; en escrituras consultar el resultado antes de reintentar para evitar duplicados |

No registrar contraseñas, JWT, cookies, URLs prefirmadas ni cuerpos sensibles en consola o telemetría. `X-Correlation-Id` facilita soporte; no autoriza el acceso. El contrato definitivo de errores y la integración real entre módulos siguen PENDIENTES.
