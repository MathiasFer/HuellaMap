# HuellaMap

HuellaMap es una plataforma académica para reportar y encontrar mascotas perdidas, avistadas, encontradas o en adopción en Pichincha, Ecuador.

## Arquitectura

React y Vite sirven la aplicación web. Keycloak administra el realm `huellamap` y emite tokens mediante OpenID Connect con Authorization Code y PKCE S256. Reports, construido con Java 21 y Spring Boot, valida el JWT y aplica las reglas de propiedad. PostgreSQL con PostGIS almacena los reportes, Kafka proporciona el transporte de eventos y las imágenes se guardan en almacenamiento privado compatible con S3.

En desarrollo, Compose conecta los servicios por nombre en una red propia. Vite reenvía `/api` a Reports y el navegador autentica directamente con Keycloak. Keycloak tiene su propia base PostgreSQL. SeaweedFS usa un volumen para los objetos locales y Reports conserva su cliente S3. Elasticsearch y n8n son perfiles opcionales. En AWS, el despliegue sigue gestionado por Terraform y GitHub Actions, con un ALB, Nginx y un host de datos separado.

## Estructura del repositorio

| Ruta | Contenido |
| --- | --- |
| `frontend/` | Aplicación React y TypeScript con Vite y `package-lock.json`. |
| `services/identity-service/` | Imagen, realm y Compose independiente de Keycloak. |
| `services/reports-service/` | API Spring Boot, POM de Maven, Dockerfile y Compose independiente. |
| `services/search-service/` | Espacio reservado para el futuro servicio de búsqueda. |
| `contracts/` | Contratos OpenAPI y de eventos. |
| `infrastructure/` | Configuración de infraestructura y despliegue. |
| `scripts/`, `tests/` y `.github/workflows/` | Automatización, pruebas y CI/CD. |

Reports incluye Maven Wrapper 3.9.9 con verificación SHA-256. El Dockerfile usa esa misma versión con Java 21. El frontend usa `npm ci` y su lockfile. Cada proyecto conserva sus comandos propios.

## Requisitos

- Docker Desktop en modo Linux y Docker Compose v2.24.4 o superior. En Windows, usa WSL con Python 3, OpenSSL y la integración de Docker para las pruebas de extremo a extremo.
- Acceso a registros y repositorios de paquetes en la primera descarga o compilación.
- Para ejecutar la compilación y las pruebas de Reports fuera de los contenedores, instala Java 21. El wrapper descarga Maven. Para ejecutar Vite y las comprobaciones en el host, Node.js 22.12 o superior y npm. La suite Bash también funciona desde WSL con Docker Desktop integrado.

## Arranque desde PowerShell

Ejecuta estos comandos desde la raíz del repositorio.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build
docker compose ps
docker compose logs -f
```

Espera a que frontend, Keycloak y Reports estén saludables. `s3-init` termina con código 0 después de preparar el bucket.

| Servicio | URL local predeterminada |
| --- | --- |
| Frontend | [http://localhost:5173](http://localhost:5173) |
| Keycloak | [http://127.0.0.1:8181/auth/](http://127.0.0.1:8181/auth/) |
| Descubrimiento del realm | [OpenID Connect](http://127.0.0.1:8181/auth/realms/huellamap/.well-known/openid-configuration) |
| Reports | [Listar reportes](http://localhost:8282/api/reports) |
| Elasticsearch opcional | [http://localhost:9290](http://localhost:9290) |
| n8n opcional | [http://localhost:5680](http://localhost:5680) |

Abre el frontend con `localhost`, que coincide con el callback web registrado. PostgreSQL, Kafka y almacenamiento de imágenes quedan dentro de la red de Compose.

## Recarga automática e independencia

El frontend del Compose raíz ejecuta Vite en modo desarrollo. Edita archivos de `frontend/src/` y los cambios aparecen en el navegador por HMR. Las dependencias instaladas viven en un volumen separado de los archivos montados desde Windows.

```powershell
docker compose up -d --no-deps --build reports-service
docker compose up -d --no-deps --build identity-service
docker compose restart frontend
docker compose logs -f reports-service
docker compose logs -f identity-service
docker compose logs -f frontend
```

Los servicios y dependencias deben estar iniciados antes de usar `--no-deps`. Si cambia el lockfile del frontend, reinicia el contenedor para instalar las dependencias. Los [comandos independientes de Identity](services/identity-service/README.md) y los [de Reports](services/reports-service/README.md) siguen disponibles.

Para ejecutar Vite en el host en vez del contenedor del frontend:

```powershell
docker compose stop frontend
docker compose up -d --build reports-service
$env:VITE_API_PROXY_TARGET = 'http://127.0.0.1:8282'
$env:VITE_OIDC_AUTHORITY = 'http://127.0.0.1:8181/auth/realms/huellamap'
Push-Location frontend
npm ci
npm run dev -- --strictPort
Pop-Location
```

## Variables, perfiles y datos

`.env.example` contiene valores de desarrollo. Compose lee el `.env` de la raíz, que Git ignora. Si cambias `LOCAL_IDENTITY_PORT` o `LOCAL_REPORTS_PORT`, ajusta las URLs de pruebas y de Vite en el host. Usa valores locales separados de QA y PROD. Las credenciales S3 locales autentican únicamente contra SeaweedFS. Mantén estable LOCAL_S3_ENCRYPTION_KEY mientras conserves el volumen de imágenes. La plantilla incluye una clave desechable de desarrollo.

Groq está desactivado por defecto y puedes crear reportes manualmente, con o sin imagen. Para probar sugerencias, configura `LOCAL_GROQ_ENABLED=true` y `LOCAL_GROQ_API_KEY` en tu `.env`. Guarda también una clave local aleatoria en `N8N_ENCRYPTION_KEY` antes de iniciar n8n. Reports mantiene desactivada la integración de automatización en el Compose raíz.

```powershell
docker compose --profile search up -d elasticsearch
docker compose --profile automation up -d n8n
docker compose --profile search --profile automation down
```

`docker compose down` detiene el entorno y conserva los volúmenes. Si iniciaste perfiles, usa el último comando para detenerlos también. Al volver a arrancar, las cuentas, reportes e imágenes siguen en sus volúmenes.

## Nx en el monorepo

Nx ejecuta las herramientas que ya usa cada proyecto. Instala el lockfile de la raíz para Nx y el del frontend para sus tareas en el host.

```powershell
npm ci
npm ci --prefix frontend
npm exec -- nx show projects
npm exec -- nx graph
git fetch origin dev
npm exec -- nx show projects --affected --base=origin/dev
npm exec -- nx affected -t lint --base=origin/dev
```

| Proyecto | Targets |
| --- | --- |
| `identity-service` | `build`, `test` (realm), `test-integration` (Keycloak real), `serve`, `container-rebuild`, `container-logs`. |
| `reports-service` | `build` y `test` (Maven Wrapper), `test-e2e` (Compose raíz activo), `serve`, `container-rebuild`, `container-logs`. |
| `frontend` | `build`, `test`, `lint`, `serve` (Compose con HMR), `container-restart`, `container-logs`. |

```powershell
npm exec -- nx run-many -t test -p identity-service reports-service frontend
npm exec -- nx run identity-service:test-integration
npm exec -- nx run reports-service:test-e2e
npm exec -- nx run reports-service:container-rebuild
npm exec -- nx run frontend:serve
```

El grafo representa las dependencias de integración: Reports valida tokens de Identity y el frontend consume ambos servicios. Nx usa estas aristas para detectar afectados. Los targets siguen pudiendo ejecutarse por separado. El lockfile de Nx y los contratos participan en la detección de cambios. Los targets con Docker también declaran sus entradas de configuración local.

Solo el lint estático del frontend usa caché. Las pruebas de integración, E2E, cambios de contenedores y despliegues se ejecutan cada vez. El build del frontend también se ejecuta cada vez porque puede depender de su configuración local. Los workflows de GitHub Actions conservan sus comandos actuales.

[Estándar de arquitectura hexagonal y brechas de Reports](docs/hexagonal-architecture.md)

## Pruebas

```powershell
Push-Location services/reports-service
.\mvnw.cmd -B verify
Pop-Location
python tests/identity/test_realm_config.py
wsl -- bash -lc 'cd /mnt/c/Projects/HuellaMap && bash tests/identity/run-integration.sh'
wsl -- bash -lc 'cd /mnt/c/Projects/HuellaMap && bash tests/cicd/run-tests.sh'
docker compose exec frontend npm run lint
docker compose exec frontend npm test
docker compose exec frontend npm run build
```

El E2E de Reports registra dos cuentas desechables, comprueba PKCE y JWT, prueba creación, almacenamiento de imágenes y aislamiento entre usuarios, y cierra el reporte de prueba. El target usa el callback de escritorio registrado y permite dejar Vite en ejecución.

```powershell
npm exec -- nx run reports-service:test-e2e
```

## Solución de problemas

- **Puerto ocupado.** Cambia el puerto de Reports o Identity en `.env` y vuelve a levantar el stack. El frontend utiliza el puerto 5173 para el callback web.
- **Un contenedor sigue iniciando.** Ejecuta `docker compose ps -a` y consulta los logs de `identity-service`, `reports-service` o `s3-init`. Revisa la memoria disponible para Docker si varios servicios se reinician.
- **Callback incorrecto.** Abre el frontend en `http://localhost:5173` y comprueba que el issuer de descubrimiento coincide con la configuración del navegador y Reports.
- **Cambio de contraseña de base de datos.** El valor de inicialización se aplica al crear el volumen. Para datos existentes, utiliza la contraseña local original o cambia la contraseña dentro de la base de forma explícita.

- **n8n independiente.** Si el Compose específico de Reports muestra `command sh not found`, usa el perfil `automation` del Compose raíz. La corrección del punto de entrada se aplica allí. Queda pendiente trasladarla al Compose independiente.

## Entrega y entornos

El hostname universitario previsto para QA es `https://matiasfernandezqa1.distribuidauce.org`. El desarrollo local funciona con direcciones de loopback. El flujo de ramas es `feature/HM-XX-task-description` → `dev` → `qa` → `prod`. QA valida pruebas unitarias, funcionales, de carga y E2E autenticadas. PROD requiere la aprobación del PR y la versión exacta validada en QA.

Consulta la [guía de Terraform](infrastructure/terraform/README.md), la [configuración de rutas de QA](docs/qa-reverse-proxy.md) y las [reglas de aprobación de PROD](docs/github-settings-production-gate.md). Los secretos de los entornos se almacenan en SSM SecureString y GitHub Environments.
