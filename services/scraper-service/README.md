# Scraper Service (HM-59)

Recolecta publicaciones de mascotas perdidas, encontradas y en adopción, oculta los datos personales, guarda una copia limpia de
sus fotos y avisa con un evento [`post.collected`](../../contracts/events/scraper/README.md) (borrador).

Viene del proyecto `ScaperHuellaMap`. Se conservan la lectura con Playwright, la arquitectura hexagonal, la publicación original
única, `shared_in` y los reintentos de imágenes.

## Fuentes y sesión

- `sources.json` (privado, ver `sources.example.json`) lista los grupos. Cada uno necesita ser `PUBLIC`, un motivo escrito y fechas de
  aprobación y vencimiento. Sin eso no se abre, y la recolección lo indica.
- El servicio **no puede comprobar** que un grupo sea público ni que el permiso exista: lo declara quien edita el archivo.
- `cookies.json` da acceso a una cuenta. Nunca va en Git, en la imagen ni en los registros. **Antes de usarlo fuera de este equipo hay
  que decidir si leer con una sesión cumple las condiciones de la plataforma y el límite de HM-59 (solo fuentes públicas).**

## Uso

```
docker compose up -d --build                 # base de datos, fotos, migraciones y API en http://localhost:8099/docs
docker compose --profile collect up -d worker # atiende los pedidos; necesita cookies.json y sources.json
```

| Comando | Qué hace |
|---|---|
| `worker` | Espera los pedidos de un administrador, recolecta, guarda y envía los eventos |
| `collect` | Solo para desarrollo, sin `DATABASE_URL`: guarda en `data/`, como el prototipo, y no produce eventos |
| `relay` | Envía los eventos pendientes |
| `migrate` | Crea o actualiza las tablas |

La API usa `OIDC_ISSUER_URI`, `OIDC_AUDIENCE` y, opcional, `OIDC_JWKS_URI`. Solo entra el rol `ADMIN`.

## Recolección a pedido

No hay programación automática. `POST /api/scraper/collections` guarda el pedido y el `worker` lo toma. `GET /api/scraper/status` da el estado,
el intervalo pendiente y las últimas diez recolecciones.

- **Intervalo por fuente:** desde la última lectura completa, menos un margen por si algo se aprobó tarde. Nunca más de 36 horas atrás ni antes del
  28 de diciembre de 2026. Solo una lectura completa avanza la cobertura (`checkpoint.covered_until`), hasta la hora en que empezó.
- **Un hueco de más de 36 horas** ya no se puede recuperar: la API lo muestra en `missed`.
- **Uno a la vez:** un índice único permite un solo pedido activo y un bloqueo un solo `worker`.

| Variable | Uso |
|---|---|
| `DATABASE_URL`, `S3_BUCKET` | PostgreSQL y almacenamiento. Van juntas |
| `S3_ENDPOINT_URL` | Solo para un S3 local |
| `RABBITMQ_URL`, `EVENT_EXCHANGE`, `EVENT_ROUTING_KEY` | Van juntas y no tienen valor por defecto: los nombres son de HM-53 |
| `MQTT_URL` | Opcional: `mqtts://usuario:clave@servidor:puerto/tema`. Sin ella no hay telemetría |
| `HUELLAMAP_OVERLAP_MINUTES` | Margen que se relee. 120 por defecto, de 0 a 720 |
| `HUELLAMAP_COOKIES_FILE`, `HUELLAMAP_SOURCES_FILE`, `HUELLAMAP_DATA_DIR` | Archivos |

## Garantías

- **Datos personales:** antes de guardar se ocultan teléfonos, correos, cédulas, cuentas, enlaces, usuarios y los nombres en frases como
  "contactar a…". De un perfil no se guarda nombre, identificador ni enlace: queda el enlace del grupo donde se compartió.
  Un patrón no encuentra todos los nombres ni lee el texto dentro de una foto, por eso nada se publica sin revisión.
- **Fotos:** solo desde los servidores de imágenes de la plataforma, sin redirecciones. Se valida el formato real, se reconstruyen como
  JPEG de hasta 1600 px y se pierden los metadatos. El nombre es el hash del contenido.
- **Eventos:** uno por original, cuando ninguna de sus fotos puede llegar todavía. El estado y el evento cambian en la misma transacción.
  Se marca como enviado solo cuando RabbitMQ lo confirma: puede llegar repetido, nunca perderse.
- **Lectura:** una corrida a la vez, pausa entre grupos y tres intentos. Una sesión vencida detiene la recolección. Una lectura incompleta no
  avanza el punto de control.
- **API:** solo cantidades y fechas, y solo para `ADMIN`. No sirve publicaciones.

## Telemetría (HM-70)

Con `MQTT_URL`, el `worker` publica el inicio, el avance por fuente, el final y un latido cada 30 segundos ([mensajes](../../contracts/events/scraper-telemetry/README.md)).
Solo lleva cantidades y fechas. Si el broker falla, la corrida sigue igual. Al iniciar, el `worker` repite el último estado del historial. El monitor y el aviso por falta de latidos están en el
[servidor de datos](../../docs/hm-68-qa-integration.md#scraper-telemetry).

## Lambda de imágenes

`adapters/aws_lambda.py` hace la misma limpieza para lo que se suba a `incoming/`: deja la foto en `raw-posts/<sha256>.jpg` y el resultado
en `image-results/`. Repetir el aviso no repite el trabajo. No está desplegada y el scraper no la necesita, porque ya limpia las fotos.

Para [HM-68](https://github.com/MathiasFer/HuellaMap/issues/206): el aviso debe filtrar `incoming/`; permisos de lectura en `incoming/` e
`image-results/` y escritura en `raw-posts/` e `image-results/`, más `s3:ListBucket` para distinguir un archivo que no existe; borrar
`incoming/` en un día, porque ahí están los metadatos originales; y una cola para los fallos.

## Pruebas

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[test]"
.venv/Scripts/playwright install chromium
.venv/Scripts/python -m pytest                       # sin red ni servicios

docker compose --profile test up -d --wait database storage test-broker test-telemetry
SCRAPER_INTEGRATION=1 .venv/Scripts/python -m pytest tests/test_integration.py
```

Las 50 publicaciones de prueba son inventadas. Ninguna prueba entra a Facebook.
