# Comprobaciones E2E

Por defecto se ejecutan únicamente GET de lectura: `E2E_BASE_URL=http://127.0.0.1:8000 E2E_REPORT_DIR=/tmp/pubtube-e2e python3 scripts/e2e/run_e2e.py`. Un `E2E_USER_TOKEN` opcional añade perfil; nunca se incluye en los informes ni URLs. La ausencia del token omite perfil y no cuenta como aprobado.

El modo `E2E_MODE=auth-write` requiere **además** `E2E_TEST_ACCOUNT_CONFIRMED=yes` y credenciales `E2E_TEST_EMAIL` y `E2E_TEST_PASSWORD` de una cuenta autorizada y específicamente identificable como prueba. Hace login, perfil, refresh y logout; usa cookies en memoria y cabecera CSRF. No imprime ni guarda respuestas, contraseñas, cookies o JWT. Para registrar una cuenta nueva, además se exige `E2E_REGISTER_TEST_USER=yes`; el registro deja una cuenta persistente y no se elimina automáticamente porque no se ha confirmado una operación de borrado soportada. La protección de cookies Secure requiere HTTPS cuando así esté configurado M3. No usar cuentas personales.

Los informes JSON y Markdown enumeran escenarios aún no implementados. El modo de escritura actual **no ejecuta cargas ni programaciones**, ya que no está comprobado el modo de simulación oficial; nunca publica en YouTube. Las diez pruebas E2E solicitadas no están completas.
