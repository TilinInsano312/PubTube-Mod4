# HTTPS interno de M4 en DEV

El proxy de la UI valida el nombre gateway.pubtube.internal y confía únicamente en el certificado público instalado por SSH. La identidad privada se genera en el backend, fuera de Git, en /opt/pubtube-tls/identity/gateway.key. El certificado gateway.crt incluye el nombre interno y la IP del Gateway. Antes de su vencimiento anual, distribuir primero un archivo de confianza con ambos certificados públicos, rotar la identidad en el servidor, recargar Nginx y retirar la confianza anterior.

Usar Compose 2.24.4 o superior. Instalar gateway.conf en /opt/pubtube-tls/ y el override TLS en /opt/pubtube-mod4. Verificar que 172.30.43.0/29 esté libre. El único proxy autorizado por el Gateway es 172.30.43.2. Revisar la IP del frontend en el mapa de Nginx al cambiar de VPS.

Aplicar sobre la configuración documentada en [d6c21ef](d6c21ef.md), desde /opt/pubtube-mod4.

```sh
dc() { docker compose -p pubtube-mod4 -f docker-compose.prod.yml -f docker-compose.m4-d6c21ef.override.yml -f docker-compose.m4-tls.override.yml "$@"; }
dc config --quiet
dc run --rm --no-deps -T gateway-tls nginx -t
dc up -d --no-deps --wait gateway gateway-tls
curl -fsS --cacert /opt/pubtube-tls/identity/gateway.crt --resolve gateway.pubtube.internal:8000:127.0.0.1 https://gateway.pubtube.internal:8000/api/health
```

El puerto 8000 conserva HTTP para clientes anteriores y acepta TLS para la UI. El 443 también escucha con TLS. No enviar credenciales por HTTP. En una reversión, detener gateway-tls y recrear solo gateway con los dos primeros archivos. Coordinar el cambio con la UI antes de revertir. No desmontar los volúmenes.
