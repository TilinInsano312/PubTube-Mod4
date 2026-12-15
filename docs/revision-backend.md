# Revisión del backend M4 · 14 de diciembre de 2026

**PARTIAL**. Rama feature/fix-cross-module-integration desde origin/develop 0db04fd.
Cambios solo en PubTube-Mod4. Sin despliegue ni cambios de secretos.

## Diagnóstico y contratos de referencia

| Componente | Revisión | Evidencia y responsabilidad |
|---|---|---|
| M1 develop | 21e9134 | GET /api/content coincide con el proxy. No se encontró autorización por propietario en el controlador Nest. M1 debe acreditar el aislamiento del catálogo y de cada objeto antes de declararlo privado. |
| M2 develop | 3322917 | GET /events/{correlation_id} devuelve eventos por UUID sin verificar propietario. Hace falta un filtro por identidad verificada para cada evento. |
| M3 dev | 4bfc298 | El historial GET /api/publish ya limita al propietario. M3 debe conservar ownerId, version y cursores, y acordar con M2 una identidad de propietario para eventos. |
| M4 | 0db04fd más cambios locales | El JWT era obligatorio. Compose imponía audiencia vacía a M3 y permitía otra en M4. Se unificaron emisor y audiencia. No se conoce el entorno efectivo de la VPS. |
| UI develop | 563fb94, mismo árbol que 242590a | dashboard.api.ts usa fetch sin Bearer y añade /dashboard. El catálogo añade /api/content y se inicia al montar LibraryScreen antes de asegurar restoreSession del padre. TimelineView usa createMockActivitySource. Corregir en UI el cliente, el orden de restauración y la fuente de actividad. |

El 401 sin Bearer se reprodujo localmente. La diferencia de base puede causar rutas incorrectas según el build. El nuevo X-Error-Origin distingue gateway de module1, module3, dashboard o notifications en respuestas 401 del proxy. El valor indica el salto inmediato. Nginx conserva /api/ al reenviar la URI.

## Flujo validado por HTTP local

```mermaid
sequenceDiagram
  participant C as Cliente
  participant G as Gateway
  participant M as M3
  participant D as Dashboard
  C->>G: POST /api/auth/login
  G->>M: credenciales
  M-->>G: JWT y Set-Cookie
  G-->>C: JWT y cookie HttpOnly
  C->>G: POST /api/auth/refresh con cookie y X-CSRF-Protection
  G->>M: renovar sesión
  M-->>G: JWT y cookie rotada
  G-->>C: nueva sesión
  C->>G: GET /api/dashboard con Bearer
  G->>D: Bearer, filtros y correlación
  D->>M: GET /api/publish con Bearer y ownerId
  M-->>D: publicaciones propias
  D-->>G: conteos por fecha programada
  G-->>C: 200
```

GET /api/auth/me requiere Bearer. POST /api/auth/logout usa cookie y X-CSRF-Protection, devuelve 204 y borra la cookie. GET /api/events/{correlation_id} mantiene 503 para usuarios hasta verificar propiedad de todos los eventos. Una publicación propia puede compartir correlación con otras entidades. SSE y RabbitMQ no sustituyen esa autorización.

## Archivos y operación

- Gateway en gateway/app cambia middleware/jwt_auth.py, main.py y api/routes/{proxy,dashboard,notifications}.py. Pruebas en gateway/tests/test_module_routing.py y gateway/tests/test_jwt_auth.py.
- Dashboard en dashboard-api/dashboard_app cambia core/config.py, main.py, api/routes/dashboard.py y services/m3_history.py. Pruebas en dashboard-api/tests/test_m3_history.py.
- docker-compose.yml, docker-compose.prod.yml, README.md, dashboard-api/README.md, docs/dashboard-api.md, docs/module-integration.md y este informe.

1. Registrar digests, revisión de Compose, imagen local de M3 y configuración anterior. Verificar respaldo y migraciones de M3. Mantener GATEWAY_PUBLIC_TEST_ROUTES=false. Configurar JWT_SECRET_FILE en M4 y JWT_SECRET_KEY desde el mismo secreto en M3. Compartir JWT_ALGORITHM, JWT_ISSUER y JWT_AUDIENCE. Renovar sesiones tras cambios de claims.
2. Verificar MODULE1_URL, MODULE2_URL, MODULE3_URL, DASHBOARD_URL y DASHBOARD_M3_URL. Dejar DASHBOARD_DATABASE_URL vacío para lectura directa. Usar HTTPS, AUTH_COOKIE_SECURE, AUTH_COOKIE_SAMESITE, AUTH_ALLOWED_ORIGINS y GATEWAY_CORS_ORIGINS coherentes con la UI. Revisar VITE_API_BASE_URL en el build de UI.
3. Tras aprobación, verificar manifiestos amd64 y arm64, descargar M1/M2 develop, M4 develop, dashboard-develop y notifications-develop, construir M3 dev y recrear servicios con Compose. Verificar aparte UI develop, digests efectivos, salud, /ready, login, renovación y conteos con dos cuentas. Publicar imágenes no recrea contenedores.
4. Para revertir, restaurar Compose y variables previas, fijar digests e imagen anterior de M3 y recrear los servicios afectados. Verificar migraciones antes de revertir M3. No borrar volúmenes.

## Evidencia

- python -m pytest -q en raíz con .venv dio 239 PASS y 9 omitidas. En notifications-service dio 10 PASS y 3 omitidas. Reejecución de suites seleccionadas con PostgreSQL 16 desechable m4_isolated_test dio 15 y 2 PASS, con solapamiento. RabbitMQ y recuperación quedan sin verificar.
- python -m unittest discover -s scripts/e2e -p 'test_*.py' dio 2 PASS. Ruff con selección CI E4,E7,E9,F pasó. La selección ampliada de Ruff encontró infracciones de estilo fuera del control de CI.
- docker compose config --quiet y variante -f docker-compose.prod.yml --profile migrate con entorno desechable. docker build de gateway, dashboard-api y notifications-service en plataforma local. git diff --check.
- Uvicorn local con Gateway, Dashboard, M3 y PostgreSQL temporal. Registro 201, login 200, me 200, refresh sin CSRF 403 y con CSRF 200, programación 202, conteos 0→1 y segundo usuario 0, logout 204, refresh posterior 401. M3 en modo de publicación simulado sin scheduler y cookie sin Secure solo en loopback. M1 desconectado dio 502 autenticado. Sin navegador ni VPS.

| Criterio | Estado | Evidencia |
|---|---|---|
| AC01 | PASS | Login HTTP real |
| AC02 | NOT VERIFIED | Cookie rotada, sin recarga del navegador |
| AC03 | NOT VERIFIED | Sin M1 real ni UI integrada |
| AC04 | FAIL | LibraryScreen inicia la consulta al montar |
| AC05 | PASS | JWT de M3 aceptado por Dashboard en HTTP local |
| AC06 | PASS | GET /api/dashboard local, falta validar base del build UI |
| AC07 | NOT VERIFIED | Gateway conserva ruta, UI usa bases inconsistentes |
| AC08 | NOT VERIFIED | Expiración rechazada y renovación probada por separado |
| AC09 | NOT VERIFIED | Logout revoca cookie, limpieza visual pendiente |
| AC10 | PASS | Contratos externos preservados, M1 y M2 revisados en código |
| AC11 | PASS | Ambas rutas devuelven 401 sin JWT |
| AC12 | PASS | Diff sin credenciales reales, Compose validado sin imprimir valores |
| AC13 | NOT VERIFIED | Dos usuarios aislados en Dashboard, catálogo pendiente |
| AC14 | NOT VERIFIED | Builds backend y suites activas pasan, falta RabbitMQ y UI |
| AC15 | PASS | Dependencia documentada y denegación probada |
| AC16 | FAIL | UI aún selecciona la fuente simulada |
| AC17 | NOT VERIFIED | Compose validado, sin inspección de imágenes desplegadas |


## Protección de rutas y caché

El Compose de producción fija GATEWAY_PUBLIC_TEST_ROUTES=false. Se comprobó
el resultado de docker compose config con la variable externa en true. El
middleware limita el modo de pruebas a local y test. GET /api/content,
GET /api/dashboard y las rutas /api/auth/ devuelven Cache-Control no-store
para evitar reutilizar respuestas privadas. La UI todavía debe limpiar su
estado en memoria cuando cambia la sesión.

## Actualización del 15 de diciembre de 2026

Esta prueba reemplaza el resultado previo de catálogo desconectado.
M1 develop 469ad28 y M3 dev a621983 quedaron sincronizados con sus remotos.
En M4 se actualizaron docker-compose.prod.yml, .github/workflows/ci.yml,
module1/garage-setup.sh, .gitattributes y la documentación de configuración.

Se levantaron localmente la imagen M1 develop con digest sha256:179284bd627f959e19ab83b5e00bcec9a29eb1e2c07613d2539261f56a481e3c,
PostgreSQL con las migraciones SQL de M1, Garage y RabbitMQ. Se conectaron
Gateway, Dashboard y M3 por HTTP con un secreto temporal con espacios y CRLF
mediante JWT_SECRET_FILE en los tres procesos. Se retiraron los recursos de prueba.

- M1 reportó rabbitmq up. GET /api/content?page=1&size=10 devolvió 200 con
  Bearer y GET /api/content devolvió 401 sin sesión. La consulta fue sobre una
  base vacía. AC03 y AC13 siguen sin comprobarse en UI y con objetos privados.
- Login, refresh, dashboard de dos usuarios, filtros y logout pasaron de nuevo.
- OPTIONS para PUT en videos y thumbnails devolvió 200 al origen de prueba y
  403 a otro origen. Quedan pendientes la URL pública real y la subida en navegador.
- El despliegue requiere las variables y pasos de docs/module-integration.md.
  No se modificó la VPS.
