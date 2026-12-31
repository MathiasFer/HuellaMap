# Estándar hexagonal para microservicios de negocio

Este estándar aplica a los servicios de negocio propios de HuellaMap. Keycloak conserva su arquitectura, imagen, realm, configuración y pruebas nativas. El frontend y los módulos de infraestructura conservan sus propias convenciones.

## Capas y dirección de dependencias

La dirección de dependencias de código apunta hacia dentro. Los adaptadores y la configuración de infraestructura conocen la aplicación. La aplicación conoce el dominio y declara sus puertos. El dominio expresa sus reglas con tipos del propio negocio.

| Capa | Responsabilidad |
| --- | --- |
| `domain` | Entidades, objetos de valor, invariantes, estados y errores del negocio. Funciona sin Spring, HTTP, SQL, JWT ni Kafka. |
| `application` | Implementaciones de casos de uso. Coordinan el dominio y las transacciones y se comunican con el exterior mediante puertos. Reciben comandos, consultas y un actor con los atributos mínimos necesarios. |
| `application.port.in` | Contratos de entrada para los casos de uso. Definen operaciones y resultados. Un controlador REST o un consumidor de eventos puede invocarlos. |
| `application.port.out` | Interfaces de capacidades requeridas por los casos de uso, por ejemplo persistir un reporte, guardar una imagen, publicar un evento o pedir sugerencias a un proveedor. Dependen de tipos internos. |
| `adapter.in` | Controladores REST, consumidores Kafka y demás entradas. Validan el formato, transforman DTO, traducen la identidad autenticada a un actor y convierten los resultados y errores en respuestas de transporte. |
| `adapter.out` | Implementaciones de los puertos de salida mediante JDBC/PostGIS, S3, Kafka o HTTP. Contienen consultas, SDK, traducciones y políticas técnicas de error. |
| `infrastructure.config` | Composición de dependencias, configuración de Spring, transacciones, seguridad, observabilidad y variables por entorno. Puede conocerse como `config` si el servicio ya tiene ese paquete. |

Un adaptador de entrada llama al puerto de entrada. El caso de uso llama al puerto de salida y Spring conecta su implementación. Las decisiones de propiedad y de transición de estados pertenecen al caso de uso o al dominio. Los adaptadores validan credenciales y transporte. Usa interfaces donde exista una frontera concreta y conserva una única dirección de dependencias entre capas.

## Contratos y pruebas

- Mantener los **contratos OpenAPI** en [contracts/openapi](../contracts/openapi). Los DTO HTTP viven en el adaptador y se traducen a tipos de aplicación. Los cambios públicos se prueban contra los consumidores y se versionan si rompen compatibilidad.
- Mantener los **esquemas de eventos** en [contracts/events](../contracts/events). Definir tipo, versión, identificador, productor, consumidor, clave, datos mínimos y reglas de reintento e idempotencia. Publicar mediante un outbox cuando la escritura de negocio y el evento deban confirmarse juntos. Evitar que el esquema público copie el modelo de persistencia.
- Las **pruebas unitarias** deben cubrir invariantes y transiciones con objetos del dominio, y casos de uso con implementaciones simples de los puertos. Incluir casos nominales, errores y propiedad.
- Las **pruebas de integración** deben cubrir adaptadores con HTTP, PostGIS, almacenamiento y Kafka según corresponda. Verificar mapeo, transacciones, comportamiento de reintentos y compatibilidad con los contratos. Añadir una regla automatizada que detecte dependencias de dominio o aplicación hacia adaptadores.
- Para las **pruebas E2E**, usar Compose y cuentas aisladas para validar PKCE, JWT, autorización y los flujos de usuario. Mantener los gates actuales en los entornos desplegados.

## Brechas de Reports y trabajo posterior

Reports ya separa paquetes de API, aplicación, dominio, infraestructura y configuración. También cuenta con una interfaz de almacenamiento, outbox transaccional y pruebas de seguridad e integración. Las siguientes mejoras son propuestas para tickets posteriores.

| Trabajo propuesto | Evidencia y criterio de aceptación |
| --- | --- |
| Separar comandos, resultados y transporte HTTP | [ReportApplicationService](../services/reports-service/src/main/java/org/huellamap/reports/application/ReportApplicationService.java) importa DTO de API, `MultipartFile` y excepciones HTTP. Los casos de uso deben aceptar comandos y representar errores internos. El controlador traduce entradas y errores con el contrato actual. |
| Separar autorización de negocio de Spring Security | La aplicación recibe `Authentication` y extrae el sujeto del JWT. Introducir un actor propio creado por el adaptador, conservar las reglas de propiedad y administrador, y añadir pruebas para dueño, tercero y administrador. |
| Invertir persistencia e imágenes | La aplicación depende de `ReportRepository` y tipos de infraestructura. La interfaz de almacenamiento ya es un punto de partida. Definir puertos en aplicación y dejar SQL, PostGIS y S3 en adaptadores. Validar que la vista pública y las imágenes privadas mantengan su comportamiento. |
| Aislar proveedores externos y eventos | [GroqVisionClient](../services/reports-service/src/main/java/org/huellamap/reports/infrastructure/GroqVisionClient.java) usa HTTP y ya está en infraestructura. [OutboxPublisher](../services/reports-service/src/main/java/org/huellamap/reports/application/OutboxPublisher.java) conoce Kafka y el repositorio. [ReportEventConsumer](../services/reports-service/src/main/java/org/huellamap/reports/application/ReportEventConsumer.java) conoce Kafka y n8n. Introducir puertos separados, preservar el outbox y verificar compatibilidad, orden e idempotencia cuando aplique. |
| Reforzar pruebas de fronteras | Añadir pruebas unitarias de casos de uso con adaptadores en memoria y reglas de dependencia, manteniendo las pruebas funcionales y E2E existentes. |

## Desarrollo incremental de un servicio futuro

1. Acordar los requisitos y criterios de aceptación de un flujo concreto, incluyendo actores, datos y operaciones autorizadas.
2. Diseñar el caso de uso y modelar sus reglas y estados. Acordar cambios de API o eventos antes de implementarlos.
3. Definir los puertos que necesita ese flujo e implementar la lógica de aplicación con pruebas unitarias.
4. Implementar primero el adaptador de entrada y los adaptadores de salida necesarios. Conectar configuración y transacciones.
5. Añadir seguridad y pruebas de rechazo, integración de adaptadores y compatibilidad de contratos.
6. Integrar una operación observable en Compose y verificarla desde su cliente. Repetir el ciclo para las siguientes operaciones.
7. Preparar build, health check y rollback del servicio. Cuando el flujo selectivo de entrega esté disponible, liberar solo el servicio cambiado, conservar los artefactos de los demás y ejecutar los gates aplicables.
