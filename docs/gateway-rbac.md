# US-D8.1 · Política RBAC del Gateway

La dependencia `require_permission(Permission.…)` consume los claims que el
middleware JWT ya verificó. Exige `kind=user` explícito y un rol reconocido.
Devuelve 401 ante falta de autenticación y 403 `INSUFFICIENT_PERMISSIONS` ante
falta de permiso. D8.2 aplica la dependencia a las rutas de la matriz.

| Permiso | Rutas bajo /api | user | viewer |
|---|---|---|---|
| content:read | GET /content y GET /content/{content_path:path} para lecturas públicas de contenido autenticado | Sí | Sí |
| content:write | POST /content, /content/init, /content/{id}/listo, /content/{id}/thumbnail y /content/upload/{session}/complete. PUT /content/{id}/metadata. GET /content/{session}/part/{part} y /content/upload/{session}/status | Sí | — |
| publish:read | GET /publish y GET /publish/{id}/status | Sí | Sí |
| publish:schedule | POST /publish/schedule | Sí | — |
| publish:retry | POST /publish/{id}/now | Sí | — |
| dashboard:read | GET /dashboard | Sí | Sí |
| activity:read | GET /events/stream y /events/{correlationId} | Sí | Sí |
| notifications:read | GET /notifications, /notifications/unread-count y /notifications/stream | Sí | Sí |
| notifications:mark_read | POST /notifications/read-all y /notifications/{id}/read | Sí | Sí |
| reports:read | GET /reports/pdf, /reports/schedules, /reports/schedules/{id}, /reports/runs, /reports/runs/{id} y /reports/runs/{id}/download | Sí | Sí |
| reports:manage | POST /reports/schedules y /reports/schedules/{id}/run. PATCH y DELETE /reports/schedules/{id} | Sí | — |

El permiso solo habilita la operación. M1 conserva propiedad y visibilidad
(incluido historial exclusivo del dueño). M3, Dashboard, Reportes, Actividad
y Notificaciones conservan sus controles por propietario. Al aplicar la
matriz, mantener las rutas específicas de sesión de subida protegidas antes
del comodín de contenido y revisar qué lecturas puede alcanzar el comodín.

Conservar los controles actuales de POST /api/auth/{token,register,login,refresh,logout},
GET /api/auth/me, /api/health, las rutas de documentación y métricas y los GET
/api/content/health, /api/events/health y /api/publish/health. Las sondas de
despliegue usan credenciales de servicio. Los roles técnicos de M3 quedan
fuera de la matriz de usuario.

Para el E2E de D8.2, provisionar en M3 una cuenta descartable de DEV con
`role=viewer` y verificar login y refresh con `kind=user` y el mismo `sub`.
No se necesita un endpoint nuevo. El registro ordinario conserva `role=user`.
