# Estado general M4 — avance parcial

**PENDIENTE: el saneamiento integral y la Sprint Review no están terminados.** La fotografía de DEV y las referencias constan en [diagnóstico](00_DIAGNOSTICO_INICIAL_VPS.md); las dependencias se detallan en [solicitudes a otros módulos](03_DEPENDENCIAS_OTROS_MODULOS.md).

| Prioridad | Hallazgo | Estado |
|---|---|---|
| P0 | Gateway no comparte red con RabbitMQ y cola M4 sin consumidores | VERIFICADO EN DEV |
| P0 | SSE sin filtro por propietario en código | VERIFICADO LOCALMENTE por inspección; no se probó exposición con datos reales |
| P0 | Eventos M1 en proceso, eventos M3 sin dueño/publicación | BLOQUEADO POR DEPENDENCIA EXTERNA |
| P0 | Dashboard sin fuente configurada en arranque del servicio independiente | VERIFICADO LOCALMENTE por inspección; comportamiento desplegado autenticado no probado |
| P0 | Servicio de notificaciones no tiene consumidor productivo que persista eventos | VERIFICADO LOCALMENTE por inspección |
| P1 | Rutas de M1 para listo y thumbnail incorporadas al gateway | IMPLEMENTADO SIN VERIFICACIÓN EN DEV |
| P1 | El código del Gateway y M3 desplegados no tiene revisión verificable por etiqueta | VERIFICADO EN DEV |

Las rutas incorporadas se basan en controladores de M1 develop. Las pruebas de proxy con dobles no constituyen integración real. El worktree original contiene cambios previos que no se incorporaron ni descartaron. No se cambió configuración activa, no se hizo despliegue y no se ha demostrado flujo E2E. La integración con frontend y la demostración completa siguen pendientes; no activar SSE con eventos privados sin autorización por propietario.
