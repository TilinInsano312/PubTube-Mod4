# Endpoints del Gateway

Referencia de código de la rama de trabajo M4 y contratos M1/M3 revisados; **no equivale a operación verificada en DEV**. Base = origen del Gateway, sin `/api` al final. Salvo health y autenticación indicadas, enviar `Authorization: Bearer <JWT de usuario>`. Puede enviarse `X-Correlation-Id` sin datos personales. Los proxies preservan código y respuesta del servicio de destino; contratos completos de M1/M3 siguen siendo responsabilidad de esos equipos.

| Método y ruta | Función / entrada | Estado / dependencia |
|---|---|---|
| GET `/api/health` | Salud básica; sin JWT | VERIFICADO EN DEV: HTTP 200. No garantiza disponibilidad funcional de dependencias |
| POST `/api/auth/register` | `{displayName,email,password}`; sin JWT | IMPLEMENTADO SIN VERIFICACIÓN: proxy M3; respuesta `201` y datos de cuenta según M3 dev |
| POST `/api/auth/login` | `{email,password,remember}`; sin JWT; devuelve `access_token` y cookie de refresh | IMPLEMENTADO SIN VERIFICACIÓN: M3; comprobar cookies y CORS en origen real |
| POST `/api/auth/refresh`, `/api/auth/logout` | Cookie de sesión y `X-CSRF-Protection`; origin autorizado | IMPLEMENTADO SIN VERIFICACIÓN: proxy M3; logout devuelve 204 |
| GET `/api/auth/me` | Perfil del usuario Bearer | IMPLEMENTADO SIN VERIFICACIÓN: M3 |
| POST `/api/auth/token` | Formulario client credentials para servicios | IMPLEMENTADO SIN VERIFICACIÓN: no exponer credenciales de servicio en UI ni usar token de servicio como usuario |
| POST `/api/content/init` | `{filename,mimeType,sizeBytes,checksum}` | IMPLEMENTADO SIN VERIFICACIÓN: M1, almacenamiento y sesión |
| GET `/api/content/{sessionId}/part/{partNumber}` | URL prefirmada para PUT de una parte | IMPLEMENTADO SIN VERIFICACIÓN: URL debe ser accesible desde navegador y almacenamiento debe exponer ETag mediante CORS |
| GET `/api/content/upload/{sessionId}/status` | Partes ya cargadas | IMPLEMENTADO SIN VERIFICACIÓN: M1 |
| POST `/api/content/upload/{sessionId}/complete` | `{parts:[{PartNumber,ETag}]}` | IMPLEMENTADO SIN VERIFICACIÓN: M1 |
| GET `/api/content`, `/api/content/{id}` y rutas GET anidadas | Catálogo, contenido e historial | IMPLEMENTADO SIN VERIFICACIÓN: M1; autorización de propietario requiere comprobación E2E |
| PUT `/api/content/{id}/metadata` | `{title,description,tags,visibility}` | IMPLEMENTADO SIN VERIFICACIÓN: M1 |
| POST `/api/content/{id}/listo` | Transición a listo; cuerpo según M1 | IMPLEMENTADO SIN VERIFICACIÓN: PR #21, no asumir desplegado |
| POST `/api/content/{id}/thumbnail` | `multipart/form-data`, campo `file` | IMPLEMENTADO SIN VERIFICACIÓN: PR #21, no asumir desplegado |
| POST `/api/publish/schedule` | `{contentId,scheduleAt,timezone}` | IMPLEMENTADO SIN VERIFICACIÓN: M3; 202 según contrato revisado |
| GET `/api/publish/{id}/status` | Estado de publicación del propietario | IMPLEMENTADO SIN VERIFICACIÓN: M3 |
| POST `/api/publish/{id}/now` | Proxy existente | BLOQUEADO POR DEPENDENCIA EXTERNA: M3 revisado no expone operación; no integrar |
| GET `/api/dashboard?from=YYYY-MM-DD&to=YYYY-MM-DD` | Espera `{status:"ok",data:{scheduled,published,failed}}` | PENDIENTE: fuente autorizada y disponibilidad real; no asumir conteos en DEV |
| GET `/api/notifications?unreadOnly=true&limit=50&offset=0` | Lista paginada del destinatario | IMPLEMENTADO SIN VERIFICACIÓN: servicio y consumidor; requiere token de usuario y persistencia |
| GET `/api/notifications/unread-count` | Cantidad no leída | IMPLEMENTADO SIN VERIFICACIÓN: cambio de rama de trabajo; no asumir disponible en DEV |
| POST `/api/notifications/{id}/read`, `/api/notifications/read-all` | Marcar una o todas como leídas | IMPLEMENTADO SIN VERIFICACIÓN: cambio de rama de trabajo; no asumir disponible en DEV |
| GET `/api/events/stream` | SSE, `correlationId` opcional y `Last-Event-ID` | PENDIENTE: privacidad y contrato de propietario deben verificarse en despliegue; eventos sin propietario verificable no deben distribuirse |
| GET `/api/events/{correlationId}` | Historial de correlación | PENDIENTE: cambio de rama responde 503 hasta disponer autorización de propiedad; correlación no es autorización |
| GET `/api/notifications/stream` | SSE durable de notificaciones; `Last-Event-ID` opcional | IMPLEMENTADO SIN VERIFICACIÓN: desactivado por defecto, requiere migración y fuente de destinatario autorizada |

El catálogo es descriptivo: para cada respuesta y validación upstream consultar el contrato del módulo propietario y el OpenAPI generado. Los endpoints listados no son garantía de disponibilidad en DEV. Véase [errores](ERRORES.md) y [matriz UI](MATRIZ_COMPATIBILIDAD_UI.md).
