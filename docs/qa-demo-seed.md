# Seed determinista de datos demo para QA

`scripts/seed-qa-demo.py` crea una cohorte sintética y reproducible de **100 reportes** para validar
Reports, Search y Analytics sin usar datos reales. Por defecto solo hace un simulacro: escribir en
PostgreSQL o S3 requiere `--execute` y los controles de entorno descritos abajo.

> Datos 100 % sintéticos. No se deben usar para métricas reales ni para demostrar recuperaciones
> verificadas. Las fotos son PNG generados localmente.

## 1. Contenido del seed

- 100 reportes, 25 por cada tipo: `LOST`, `SIGHTED`, `FOUND`, `ADOPTION`.
- Estados: 60 `PUBLISHED`, 30 `CLOSED` y 10 `REMOVED`, con motivos de cierre válidos.
- Especies, sexos, tamaños, edades, colores y razas dentro de los valores admitidos por Reports.
- 12 publicadores sintéticos con UUID determinista.
- 50 fotos PNG válidas; 15 marcadas con `public_display=true`.
- 4 meses históricos completos más reportes recientes hasta la fecha ancla.
- 12 sondas de radio al norte del centro de Quito, entre 0,3 y 15 km.
- Localidades de Quito y una localidad rara (`La Tola`) para probar la supresión de Analytics.
- 140 eventos de outbox: un `ReportCreated` por reporte y un `ReportClosed` por cada reporte
  cerrado o retirado.

El resultado esperado para cualquier fecha ancla es:

```text
reports: 100
types: ADOPTION=25 FOUND=25 LOST=25 SIGHTED=25
statuses: CLOSED=30 PUBLISHED=60 REMOVED=10
species: CAT=32 DOG=36 OTHER=32
users: 12
images: 50 (15 public)
outbox events: 140
```

Los IDs, slugs, textos, coordenadas e imágenes son UUIDv5 o derivados de una semilla fija. Cambiar
`--anchor` solo mueve las fechas; no cambia la identidad de los reportes. Ejecutar el mismo ancla dos
veces produce los mismos datos.

### Sondas de radio

Centro de referencia: `(-0.181, -78.484)`.

| Índice | Distancia objetivo | Localidad |
|---|---:|---|
| 60 | 0,3 km | La Carolina |
| 61 | 0,7 km | La Carolina |
| 62 | 0,9 km | La Carolina |
| 63 | 1,5 km | Iñaquito |
| 64 | 2,5 km | Iñaquito |
| 65 | 4,0 km | Iñaquito |
| 70 | 4,8 km | Iñaquito |
| 71 | 6,0 km | El Condado |
| 72 | 8,0 km | El Condado |
| 73 | 9,5 km | El Condado |
| 74 | 12,0 km | Calderón |
| 75 | 15,0 km | Calderón |

Con `--anchor 2026-06-15` los conteos visibles son 7 reportes a 1 km, 27 a 5 km y 37 a 10 km.

### Analytics y privacidad

Con `--anchor 2026-06-15` el seed deja ejemplos utilizables con `k=5`:

- Por encima del umbral: `2026-05 FOUND/DOG = 9`, `2026-05 FOUND/CAT = 8`,
  `2026-02 LOST/DOG = 7`.
- Por debajo del umbral: localidades con un solo reporte en un mes.
- `La Tola`: 4 reportes en total, por debajo de `k`, para comprobar la agrupación o supresión.

La consulta de Analytics debe cubrir meses completos. Los retirados se excluyen de la cohorte, como
en el servicio real.

### Outbox y notificaciones

Los eventos se insertan con `published_at = NULL`, `attempts = 0`, `last_error` marcado y
`claimed_until = 'infinity'`. El publicador de Reports solo reclama filas con
`claimed_until IS NULL OR claimed_until < now()`, por lo que **no se publican ni disparan n8n**
mientras no se liberen explícitamente. El seed no libera eventos.

## 2. Requisitos

- Python 3.10 o superior.
- `psql` en el host o acceso a un contenedor PostgreSQL con `psql`.
- Para fotos S3: `boto3` o AWS CLI. El endpoint y las credenciales deben apuntar al S3 local/QA
  correcto.
- En local, PostgreSQL y S3 deben estar en loopback. Para QA se exige además un bucket cuyo nombre
  contenga `qa` y el marcador de entorno.

## 3. Comandos locales

Variables usadas en los ejemplos:

```powershell
$env:REPORTS_DB_PASSWORD = "reports-local-only"
$env:AWS_ACCESS_KEY_ID = "huellamap-local"
$env:AWS_SECRET_ACCESS_KEY = "huellamap-local-storage-only"
$env:AWS_DEFAULT_REGION = "us-east-1"
```

Simulacro y artefactos, sin escribir nada:

```powershell
python scripts/seed-qa-demo.py --anchor 2026-06-15 `
  --manifest-out artifacts/qa-demo-seed/manifest.json `
  --sql-out artifacts/qa-demo-seed/seed.sql
```

Escritura local usando el contenedor de PostgreSQL del compose local y SeaweedFS:

```powershell
python scripts/seed-qa-demo.py --execute --anchor 2026-06-15 `
  --db-port 5433 --psql-container huellamap-local-postgres-1 `
  --photos s3 --s3-endpoint http://127.0.0.1:8333 `
  --s3-bucket huellamap-reports-local `
  --manifest-out artifacts/qa-demo-seed/manifest.json
```

Sin fotos:

```powershell
python scripts/seed-qa-demo.py --execute --anchor 2026-06-15 `
  --db-port 5433 --psql-container huellamap-local-postgres-1 --photos none
```

El comando imprime el resumen, los IDs de las sondas, los grupos de Analytics y la ruta del
manifiesto. El manifiesto contiene los IDs de reportes, imágenes y eventos para verificaciones
posteriores.

## 4. Verificación local ejecutada

Validación realizada el 2026-12-14 con `--anchor 2026-06-15` contra el compose local:

- PostgreSQL `huellamap-local-postgres-1`, base `reports`, Flyway `6`.
- SeaweedFS en `http://127.0.0.1:8333`, bucket `huellamap-reports-local`.
- Estado previo: 67 reportes, 0 filas marcadas por el seed.

Resultados tras `--execute`:

```text
reports totales: 167 (67 previos + 100 del seed)
filas marcadas: 100
types del seed: ADOPTION=25 FOUND=25 LOST=25 SIGHTED=25
statuses del seed: CLOSED=30 PUBLISHED=60 REMOVED=10
imágenes del seed: 50 (15 públicas)
outbox del seed: 140, todos retenidos (published_at NULL, claimed_until infinity)
historial de estado: 140 filas
sin coordenadas: 5; con coordenadas: 95
filas inconsistentes de estado/cierre/vigencia: 0
objetos S3 del seed: 50, PNG válidos
```

Pruebas unitarias:

```powershell
python -m unittest discover -s tests/qa-demo -v
```

Resultado: **17 pruebas OK**. Cubren determinismo, conteos, enums, estados, coordenadas y radios,
umbrales de Analytics, outbox, manifiesto, SQL idempotente, PNG y guardas de seguridad.

## 5. Limpieza

La limpieza borra únicamente reportes con la fila de procedencia
`field_name='qa_demo_seed' AND actor_id=<UUID del marcador>`. Las cascadas eliminan imágenes,
procedencia, historial y outbox. Después borra solo las 50 claves S3 del seed (`report-images/<uuid>` deterministas), nunca un prefijo:
ese prefijo también contiene las fotos reales, porque el broker de QA solo sirve `report-images/<uuid>`.

```powershell
python scripts/seed-qa-demo.py --execute --cleanup --anchor 2026-06-15 `
  --db-port 5433 --psql-container huellamap-local-postgres-1 `
  --photos s3 --s3-endpoint http://127.0.0.1:8333 `
  --s3-bucket huellamap-reports-local
```

Resultado verificado:

```text
cleanup: removed 100 marked report rows and their 50 seed photos.
reports totales: 67
filas marcadas: 0
imágenes del seed: 0
eventos huérfanos del seed: 0
objetos S3 del seed: 0
```

## 6. Uso en QA

El script incluye las mismas guardas para QA, pero este cambio **no las ejecutó**:

```powershell
$env:QA_DEMO_SEED_ENV = "qa"
python scripts/seed-qa-demo.py --execute --environment qa --confirm-qa `
  --anchor 2026-06-15 `
  --db-host <host-qa> --db-port 5432 --db-name reports --db-user reports `
  --photos s3 --s3-endpoint <endpoint-qa> --s3-bucket <bucket-con-qa>
```

Requisitos adicionales:

- `--confirm-qa` y `QA_DEMO_SEED_ENV=qa`.
- Host de base de datos con `qa` en el nombre, o túnel loopback explícito.
- Bucket S3 con `qa` en el nombre.
- Nunca usar nombres de base, host o bucket que parezcan de producción.
- Revisar primero el manifiesto y el resumen en modo simulacro.

Los eventos quedan retenidos. Si se necesita propagación a Search/Analytics/n8n, se debe decidir y
documentar por separado la liberación controlada de los eventos; este seed no la hace.

## 7. Limitaciones y riesgos

- Compatibilidad con Flyway V8 comprobada en PostgreSQL 16 con PostGIS: dos ejecuciones dejan
  100 reportes, 50 imágenes, 140 eventos retenidos y 140 filas de historial; la limpieza deja 0.
- Search y Analytics solo reciben el seed mediante el backfill de Reports (los eventos del seed quedan
  retenidos). La limpieza borra filas de Reports pero no emite eventos: los documentos ya proyectados
  en Search y Analytics no se eliminan con ella.
- No se validó de extremo a extremo el pipeline Search/Analytics ni la interfaz web; la evidencia es
  a nivel de PostgreSQL, S3 y pruebas unitarias.
- No se llamó a Groq ni a servicios externos.
- Las fotos son sintéticas y no representan animales reales.
- La liberación de outbox queda fuera de este cambio para evitar notificaciones no deseadas.
- Desde la versión V11 de Reports, un evento retenido bloquea los eventos posteriores de su reporte, también los del backfill.
  Antes del backfill hay que apartarlos con `scripts/park-seed-events.py`, sin publicarlos.
- El seed no crea usuarios de Identity: usa UUID de publicadores sintéticos. Las relaciones con
  identidad no aplican en la base de Reports.
