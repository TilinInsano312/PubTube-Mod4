# Contrato propuesto de identidad y propiedad de contenido

Seguimiento en [M4 #43](https://github.com/TilinInsano312/PubTube-Mod4/issues/43) y [M1 #41](https://github.com/sebasinmas/pubtube-modulo1/issues/41).

## Decisión

M4 valida el JWT de usuario y reenvía su encabezado Authorization a M1. M1 confirma la identidad consultando directamente el endpoint interno GET /api/auth/me de M3 con ese mismo bearer. M1 establece request.user.sub con data.id de la respuesta válida de M3. Esta opción reutiliza el emisor existente y evita distribuir el secreto de firma HS256 a M1.

## Contrato por módulo

| Módulo | Responsabilidad |
|---|---|
| M4 | Mantener la validación del JWT y conservar el bearer al enviar solicitudes de contenido a M1. Dejar M1 accesible solo desde las redes autorizadas del despliegue. Probar que el proxy conserva el bearer y que una sesión inválida queda rechazada. |
| M1 | Configurar M3_AUTH_BASE_URL como origen interno controlado por el despliegue, por ejemplo http://module3-api:8000 en la red privada local. Consultar GET /api/auth/me con timeout acotado, sin redirecciones, sin cookies y sin reenviar otros encabezados de identidad. Reutilizar el resultado dentro de la misma solicitud. Usar exclusivamente data.id, un UUID de cuenta, como propietario. |
| M3 | Mantener GET /api/auth/me y su respuesta HTTP 200 con status: ok y data.id para usuarios activos. Mantener el rechazo de tokens inválidos, usuarios inactivos y credenciales de servicio para esa ruta. El contrato actual cubre estos requisitos. |
| M2 | Mantener el contrato vigente de eventos. No participa en la autorización HTTP de M1. |

Para entornos con tráfico entre hosts, proteger el transporte interno y validar la identidad del servidor. El origen de M3 es fijo por despliegue. No se deriva de la solicitud ni se registra el JWT en logs.

## HTTP y ejemplos

El acceso a contenido usa el token obtenido de `POST /api/auth/login`.
Ejemplo ilustrativo del formato que ya devuelve M3, con token redactado y
duración de ejemplo en segundos.

```json
{
  "access_token": "<jwt-de-acceso>",
  "token_type": "Bearer",
  "expires_in": 1800
}
```

### UI → M4 → M1

```http
GET /api/content/97a32d46-f749-4774-ac86-9bb2f06d16a0/history HTTP/1.1
Authorization: Bearer <jwt-de-acceso>
Accept: application/json
X-Correlation-Id: 97344129-66bb-4666-8b8b-4c1a63e2f45c
```

| Header | Regla |
|---|---|
| `Authorization` | Obligatorio en operaciones de usuario. M4 valida y reenvía el bearer original a M1. |
| `Accept` | Usar `application/json` en las consultas JSON. |
| `Content-Type` | Usar `application/json` para cuerpos JSON. Para miniaturas multipart, conservar el tipo y el boundary del cliente. |
| `X-Correlation-Id` | Referencia de trazabilidad. M4 lo propaga o genera según su política vigente. |
| `X-User-Id`, `X-Owner-Id`, `X-User-Role` | No forman parte del contrato. M1 no los usa para establecer identidad o permisos. |

### M1 → M3

```http
GET /api/auth/me HTTP/1.1
Host: module3-api:8000
Authorization: Bearer <mismo-jwt-de-acceso>
Accept: application/json
X-Correlation-Id: 97344129-66bb-4666-8b8b-4c1a63e2f45c
```

El `Host` sale de `M3_AUTH_BASE_URL`. La consulta no lleva cuerpo.
Ejemplo del esquema de respuesta `200` implementado por M3, con datos ficticios.

```json
{
  "status": "ok",
  "data": {
    "id": "84f5ce4a-47c7-47b9-b38d-8f05a1bade2f",
    "email": "cuenta-a@example.test",
    "displayName": "Cuenta A",
    "role": "user",
    "createdAt": "2026-12-18T13:30:00Z"
  }
}
```

M1 exige HTTP `200`, JSON con `status: "ok"` y `data.id` en formato UUID
canónico. Solo mapea ese identificador a `request.user.sub` y a `owner_id`
al crear contenido. Los demás campos son informativos y se descartan para
esta decisión. En las operaciones de contenido, cualquier `ownerId` recibido
en el cuerpo se ignora o rechaza según el esquema de la ruta.

### Errores públicos propuestos para M1

Mantener el formato de errores de M1 y usar la misma respuesta para un
recurso ajeno y uno inexistente. Ejemplo del cuerpo propuesto para ambos:

```json
{
  "statusCode": 404,
  "error": "CONTENT_NOT_FOUND",
  "message": "Contenido no encontrado"
}
```

M1 traduce el `401` o `403` de M3 al estado correspondiente sin reenviar su
cuerpo. Timeout, error de transporte, respuesta malformada u otro estado
inesperado de M3 se traducen a `503`. M4 conserva el resultado HTTP de M1
según el comportamiento vigente de su proxy.

## Reglas de acceso de M1

- Aplicar identidad verificada a catálogo, consultas de contenido e historial, metadatos, miniaturas, cambios de estado e inicio, consulta, partes y cierre de subida.
- Al crear una subida, persistir el UUID verificado como owner_id. Filtrar listados y totales por propietario antes de paginar. Comparar el propietario en la consulta o escritura transaccional e impedir emisiones de eventos ante una denegación.
- Tratar contenido legado sin dueño como inaccesible por las rutas privadas hasta que exista una asignación autorizada. Cualquier acceso compartido o público requiere una política separada.
- Revisar la deduplicación. Un resultado de checksum ya existente no debe revelar el identificador del contenido privado de otra cuenta.
- Los flujos técnicos de módulos se autorizan por separado según su contrato. Las credenciales de servicio no adquieren permisos de usuario.

| Resultado | Respuesta al cliente |
|---|---|
| Bearer ausente, inválido o cuenta inactiva | 401 |
| Credencial válida que no representa un usuario autorizado | 403 |
| Recurso privado ajeno, sin propietario verificable o inexistente | 404 con el mismo cuerpo |
| M3 no responde o su respuesta no cumple el contrato | 503, sin ejecutar la operación |

## Evidencia y aceptación

- Ejecutar con dos cuentas emitidas por M3 y un MP4 desechable. A inicia y completa la subida desde Chromium. M1 persiste su UUID y lo incluye como ownerId en los eventos correspondientes.
- A lista, consulta y edita su contenido. B queda fuera del catálogo y no obtiene historial, partes, miniaturas ni permisos de escritura sobre el contenido de A. Verificar que una modificación denegada no cambia la versión persistida.
- Cubrir token inválido o de servicio, respuesta inválida o caída de M3, e identidad enviada por el cliente sin un bearer válido.
- Verificar que el rechazo de B en recursos privados coincide con el de un ID inexistente y que se preservan los flujos técnicos autorizados.
- Guardar evidencia con estados HTTP y referencias de correlación, sin tokens ni direcciones privadas.

## Estado

Propuesta para revisión. El código actual de M1 espera request.user.sub y aún requiere el adaptador y el control por recurso. La prueba E2E con este contrato queda pendiente hasta que se implemente ese trabajo.

### Verificación local del contrato

- Una sesión emitida por M3 mediante el Gateway consultó el endpoint interno de M3 desde el contenedor de M1. Obtuvo 200 y data.id coincidió con el UUID de registro.
- Desde M1, el endpoint de M3 respondió 401 sin bearer. Desde la red Docker, M3 y M4 devolvieron 401 con un bearer inválido.
- El proxy de M4 conserva Authorization para solicitudes normales y ya tiene pruebas que comprueban su reenvío en operaciones de contenido.

En el Compose de producción de M4, `module1-api` recibe `M3_AUTH_BASE_URL` con valor predeterminado `http://module3-api:8000`. M1 deberá consumir esta variable al implementar el adaptador.
