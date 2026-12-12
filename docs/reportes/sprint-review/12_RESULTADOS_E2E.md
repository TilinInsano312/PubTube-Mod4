# Resultados E2E DEV

**VERIFICADO EN DEV:** smoke de solo lectura con `E2E_BASE_URL=http://127.0.0.1:8000` y destino de reporte temporal: 2/2 checks, health 200 y dashboard sin JWT 401. La suite actual no implementa los escenarios de escritura. Comprobaciones adicionales con JWT sintético de prueba: notificaciones 200 para usuario y 403 para servicio, dashboard 503 y SSE 503 mientras faltan sus fuentes/autorizadores. No se mostraron JWT ni se escribieron datos de usuario.

**PENDIENTE:** registro/login/refresh/logout reales, carga y metadatos, programación en modo de simulación oficial, eventos M1→M2→M4, notificaciones por mensaje, aislamiento entre cuentas reales, SSE y trazabilidad de extremo a extremo. No se ha confirmado simulación M3 ni se han utilizado credenciales de cuentas de prueba. Ninguna publicación fue enviada a YouTube.

La rama `codex/e2e-isolation` contiene el modo `auth-write`, que exige `E2E_TEST_ACCOUNT_CONFIRMED=yes` y credenciales explícitas, además de una prueba aislada de recuperación de RabbitMQ después de dos reinicios y recuperación de un mensaje persistente. Está publicada en el PR #25 y aún no está integrada; no se ejecutaron escrituras en DEV.
