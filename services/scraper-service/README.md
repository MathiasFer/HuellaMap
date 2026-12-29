# HuellaMap Scraper

Microservicio que recolecta publicaciones de mascotas perdidas, encontradas y en adopción
desde grupos de Facebook, y guarda copia de sus fotos.

## Uso

```powershell
python -m venv venv
venv\Scripts\pip install -e .
venv\Scripts\playwright install chromium
venv\Scripts\python -m huellamap_scraper --headless
```

1. Exporta las cookies de una cuenta miembro de los grupos (Cookie-Editor, formato JSON)
   a `cookies.json`. **Da acceso a la cuenta: no se sube a Git.**
2. Los grupos están en `groups.json`; para agregar uno, añade su URL.

Opciones: `--only ID` (un grupo), `--max-scrolls N`. Termina con código 1 si algún grupo falló.

| Variable | Por defecto |
|---|---|
| `HUELLAMAP_START_AT` | `2026-12-28T00:00:00-05:00` (nada anterior se guarda) |
| `HUELLAMAP_DATA_DIR` | `data` |
| `HUELLAMAP_COOKIES_FILE` | `cookies.json` |
| `HUELLAMAP_GROUPS_FILE` | `groups.json` |

Tests: `venv\Scripts\python -m unittest`

Docker:

```powershell
docker build -t huellamap-scraper .
docker run --rm --ipc=host -v "${PWD}/data:/app/data" -v "${PWD}/cookies.json:/app/cookies.json:ro" huellamap-scraper
```

## Arquitectura hexagonal

```
src/huellamap_scraper/
├── domain/        entidades y ocultamiento de datos privados
├── application/   caso de uso (collect_posts) y puertos (ports)
├── adapters/      facebook (navegador + parser), descarga HTTP, almacenamiento local
├── config.py      variables de entorno
└── __main__.py    conecta los adaptadores con el caso de uso
```

Para pasar a producción se escriben nuevos adaptadores de `PostRepository`,
`CheckpointRepository` e `ImageStorage` y se cambian en `__main__.py`.
Si Facebook cambia su formato, se ajusta `adapters/facebook/parser.py`.

## Salida (`data/posts.json`)

Se guarda **solo la publicación original**, una vez, aunque la compartan muchas veces.

```json
{
  "platform": "FACEBOOK",
  "post_id": "321",
  "source_id": "789",
  "source_name": "Mascotas perdidas Quito",
  "source_type": "GROUP",
  "is_monitored_source": false,
  "post_url": "https://www.facebook.com/groups/789/posts/321/",
  "description": "Se busca a Toby [TELEFONO_ELIMINADO]",
  "has_sensitive_info": true,
  "sensitive_info_types": ["PHONE"],
  "published_at": "2026-12-28T15:00:00Z",
  "collected_at": "2026-12-28T20:00:00Z",
  "shared_in": [
    {
      "source_id": "456",
      "source_name": "Perros perdidos",
      "post_id": "123",
      "post_url": "https://www.facebook.com/groups/456/posts/123/",
      "published_at": "2026-12-28T16:00:00Z"
    }
  ],
  "images": [{"url": "https://...", "storage_key": "images/foto.jpg"}]
}
```

- Único por `platform` + `source_id` + `post_id`.
- `source_type`: `GROUP` o `PROFILE` (perfil o página; `source_name` va en `null` por privacidad).
- `is_monitored_source`: `false` si el original salió en un grupo o perfil fuera de `groups.json`.
- `shared_in`: publicaciones de nuestros grupos que lo compartieron. Si `post_url` no se puede
  abrir (grupo privado), usa uno de estos enlaces.
- `published_at` es la fecha del original, que puede ser anterior a `HUELLAMAP_START_AT` si se
  volvió a compartir después.
- `sensitive_info_types`: `PHONE`, `EMAIL`, `ID_NUMBER`, `BANK_ACCOUNT`, `OTHER_NUMBER`.
  No detecta datos escritos dentro de las fotos.
- `images[].url` caduca en pocos días: usa siempre `storage_key`, relativa a `data/`.
  Si es `null`, la descarga falló y se reintenta en la siguiente corrida.
- Se descartan reels, publicaciones vacías y compartidos cuyo original ya no existe.

## Producción (propuesta, sin implementar)

```
EventBridge Scheduler (cada 12 h)
  └─> ECS Fargate (tarea que corre y termina)
        ├─> S3         fotos
        ├─> RDS        PostgreSQL: posts, shares, checkpoints, outbox
        └─> SNS ─> SQS evento post.collected ─> HuellaMap general
```

Evento `post.collected`, uno por cada original nueva y ya con sus fotos en S3:

```json
{
  "event_id": "uuid",
  "event_type": "post.collected",
  "version": 1,
  "occurred_at": "2026-12-28T20:00:05Z",
  "data": { "...": "el mismo JSON de arriba" }
}
```

El consumidor debe ser idempotente por `platform` + `source_id` + `post_id`: SQS puede entregar
un mensaje más de una vez.
