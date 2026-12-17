# Despliegue automático de M4 en DEV

La VPS consulta cada cinco minutos el último push a develop del workflow ci.yml mediante la API pública de GitHub. Solo descarga imágenes tras una ejecución exitosa. Compara las tres revisiones OCI con el SHA de CI y vuelve a consultar la rama antes de desplegar. Si ya están instaladas, solo revisa la salud. Una publicación parcial o una etiqueta desactualizada no modifica los contenedores.

## Instalación

Requiere Python 3.10+, systemd, Docker Compose 2.24.4+, curl, acceso de lectura a GHCR y el despliegue [DEV](d6c21ef.md) con [TLS](https.md). Usar un checkout revisado y ejecutar como administrador desde la raíz del repositorio. No habilitar WUD para estos tres servicios. El primer arranque requiere imágenes fijadas por digest y el conjunto anterior saludable.

```sh
install -D -m 0755 scripts/ops/deploy.py /usr/local/lib/pubtube-m4/deploy.py
install -m 0644 deploy/dev/pubtube-m4-deploy.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl start pubtube-m4-deploy.service
systemctl enable --now pubtube-m4-deploy.timer
journalctl -u pubtube-m4-deploy.service -n 30
```

El servicio conserva los archivos Compose de /opt/pubtube-mod4 y añade /var/lib/pubtube-m4/images.json como último override. Aplicar siempre los cuatro archivos juntos. Los cambios en Compose, en las unidades y en el propio desplegador necesitan revisión e instalación explícita. No se descarga ni ejecuta código de despliegue de la rama remota.

## Verificación y reversión

Antes de cambiar imágenes se guarda un dump de la base de notificaciones y se comprueba su índice. Se conservan los últimos siete en /var/lib/pubtube-m4/backups. El orden es dashboard-api, notifications-service y gateway con --no-deps. Puede haber interrupciones breves. Se verifican salud, digests, TLS, rutas y rechazo del perfil sin sesión. Estos controles no comprueban datos reales de M1, M2 ni M3.

Un fallo durante la aplicación deja la revisión en failed.json y restaura los digests anteriores. Si el proceso se interrumpe, pending.json solicita recuperación en la siguiente ejecución. Mientras persista el fallo, revisar el diario y no borrar el estado. Una nueva revisión exitosa permite avanzar. Para reintentar el mismo SHA tras corregir la causa, detener el timer, comprobar que el servicio esté inactivo, archivar failed.json fuera del directorio de estado y arrancar servicio y timer.

Para revertir manualmente, detener el timer, esperar a que termine el servicio, verificar que no haya pending.json y que previous.json corresponda a la versión deseada. Copiar previous.json a pending.json con permisos 0600 y ejecutar systemctl start pubtube-m4-deploy.service. Mantener el timer parado hasta que develop tenga una corrección. Conservar las imágenes anteriores. La reversión cubre contenedores y no deshace migraciones de datos. Las migraciones deben ser compatibles con la versión anterior.
