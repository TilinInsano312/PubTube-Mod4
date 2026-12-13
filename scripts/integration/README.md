# Prueba aislada de recuperación RabbitMQ

Ejecutar `scripts/integration/test_rabbitmq_recovery.sh` desde un host Docker con recursos suficientes. El script crea nombres únicos para red, broker, contenedor de prueba y volumen; no conecta a infraestructura DEV ni publica puertos. Limita el broker a 0,5 CPU y 512 MiB y el ejecutor a 0,5 CPU y 768 MiB. Al terminar elimina exclusivamente esos recursos temporales propios. Descarga dependencias de prueba en el contenedor de Python.

La prueba usa un exchange y una cola durables exclusivos, y eventos sintéticos con una política de propiedad ficticia. Comprueba recepción antes y después de reiniciar el broker, y persistencia de un mensaje pendiente entre un reinicio del consumidor y un segundo reinicio del broker. No prueba que el hub en memoria sea durable, ni que M1, M2 o M3 cumplan el contrato, ni retry/DLQ de notificaciones. El broker de DEV no debe indicarse por variables ni reiniciarse para esta prueba.
