# Analytics Service (HM-40)

Cuarto microservicio del Sprint 2. Proyecta los eventos de Reports en una base PostgreSQL propia y
expone indicadores descriptivos de los reportes registrados en HuellaMap.

> Las cifras describen **reportes registrados**. No son estadísticas completas de abandono ni de
> pérdida de mascotas, no establecen relaciones causales y los cierres "reencontrado" o "adoptado"
> son declarados por quien publicó, sin verificación. Cada respuesta incluye este aviso (`notice`),
> que además explica que los reportes conocidos solo por eventos de esquema 1 carecen de localidad,
> atributos, vigencia y tiempos (dependen del esquema 2), y remite a `dataStatus` y a
> `privacy.minimumGroupSize`.

Estado: implementado y probado localmente. **No desplegado**: QA/PROD no tienen task definition,
base ni parámetros SSM para Analytics, y el consumidor queda apagado fuera de local hasta que HM-41
apruebe el contrato de eventos.

## 1. Indicadores

Cohorte = reportes **creados** en `[from, to]` (meses completos en `America/Guayaquil`) que
cumplen los filtros (`type`, `species`, `locality`, un valor cada uno), **excluyendo los retirados
por moderación**.
Todos los totales y tasas usan la cohorte; los retirados se informan aparte.

| Indicador | Definición | Denominador | Qué NO significa |
|---|---|---|---|
| `totalReports` | Reportes de la cohorte | — | Total de animales perdidos en la ciudad |
| `status.active` | Publicados con vigencia futura | cohorte | — |
| `status.expiredWithoutClosure` | Publicados con vigencia vencida, nunca cerrados | cohorte | Que el animal no apareció |
| `status.validityUnknown` | Publicados conocidos solo por eventos v1 (sin `validUntil`) | cohorte | — |
| `status.closed` | Cerrados por quien publicó o un admin | cohorte | Mascota encontrada |
| `closuresByReason` | Cerrados por motivo declarado: REUNITED, ADOPTED, EXPIRED, UNKNOWN | cerrados | Motivo verificado |
| `removedByModeration` | Retirados por un administrador (fuera de la cohorte) | — | — |
| `declaredResolution.rate` | (REUNITED + ADOPTED) / `totalReports`; `null` si algún sumando está retenido por privacidad | cohorte | Tasa de recuperación real |
| `resolutionTime` | Horas desde creación hasta cierre declarado REUNITED/ADOPTED; mediana y p90 | resoluciones con hora de cierre fiable | Se oculta (`null`) con menos de max(5, k) casos |
| `distribution` | Reparto de la cohorte por TYPE, SPECIES, SEX, SIZE, AGE, LOCALITY, STATUS o CLOSURE_REASON (este último sobre cerrados) | cohorte | Los buckets siempre suman `total`; `UNKNOWN` = el evento no traía el dato |
| `trend` | Por día/semana ISO/mes: `created` por fecha de creación y `declaredResolutions` de la cohorte por fecha de cierre dentro del rango | — | Resoluciones sin hora fiable van en `resolutionsWithoutTime` |
| `dataQuality` | Reportes con datos completos (v2), mínimos (v1), sin clasificar; cuarentena abierta (`openQuarantine`); cobertura de offsets por partición | toda la proyección | `historyFromBeginning=false` ⇒ falta historia; `currentIntegrity=false` ⇒ hay eventos pendientes de reparación |

Cada respuesta lleva `dataStatus`, independiente de los filtros:
- `historyFromBeginning` (cobertura histórica): todas las particiones se proyectaron desde el offset 0.
- `currentIntegrity` (integridad actual): no hay entradas de cuarentena `OPEN`.
- `complete` = ambas. Si es `false`, la respuesta no debe presentarse como completa. `warnings`
  explica en español qué falta: historia, eventos por reparar, reportes solo v1 o sin clasificar.

### Política de privacidad de indicadores

`k = huellamap.analytics.privacy.minimum-group-size` (`ANALYTICS_MINIMUM_GROUP_SIZE`, por defecto 5,
mínimo 2). Se aplica igual a `summary`, `distribution`, `trend` y `dashboard`, y **a todos los
roles, ADMIN incluido**.

1. **Cohorte pequeña**: si la cohorte tiene menos de `k` reportes, la respuesta sale con
   `privacy.suppressed=true` y `data=null`. El tamaño no se revela, ni en el cuerpo ni en errores.
2. **Diferencias entre consultas**:
   - Las fechas deben cubrir meses completos (si no, 400) y cada filtro admite un solo valor.
   - Por cada mes de creación, el recuento de la consulta y su diferencia con cada consulta más
     amplia (quitando uno o varios filtros, retirados incluidos) deben ser 0 o ≥ `k`.
   - Si no se cumple, se suprime toda la respuesta. Así no se aísla un reporte restando dos
     ventanas, dos combinaciones de filtros o una localidad de "todas".
3. **Celdas pequeñas**: los valores entre 1 y `k−1` salen como `null` (estados, motivos, buckets,
   puntos de tendencia, retirados, muestras). Si en un grupo se retiene un solo valor, se retiene
   también el siguiente más pequeño (supresión complementaria), para que no se deduzca del total.
   `privacy.withheldValues` cuenta los retenidos.
4. Los grupos de estado y motivo se calculan una vez y se reutilizan en el resumen y en las
   distribuciones STATUS/CLOSURE_REASON, para que no se contradigan.
   - **Grupos encadenados**: los motivos suman `status.closed`; `sampleSize + resolutionsWithoutTime`
     suma REUNITED + ADOPTED; y los puntos de resoluciones de la tendencia suman como mucho
     `sampleSize`. Si el total de un grupo se retiene, se retienen todas sus partes distintas de
     cero. Así sus partes no pueden reconstruirlo, ni tampoco los valores retenidos a su lado.
5. Las localidades con menos de `k` reportes se agrupan en `OTHER_LOCALITIES` y nunca se nombran.

Riesgo residual: es k-anonimato de recuentos, no privacidad diferencial. Alguien que conozca por
fuera casi todos los reportes de un grupo ≥ k podría deducir el resto. Las tasas y los tiempos solo
se publican sobre grupos no retenidos.

Otras garantías:
- Tamaño y edad son texto libre en Reports; se clasifican (SMALL/MEDIUM/LARGE/OTHER,
  YOUNG/JUVENILE/ADULT/SENIOR/OTHER) y **el texto nunca se guarda**.
- La localidad se compara sin mayúsculas ni acentos.
- No se guarda ni devuelve `publisherId`, `actorId`, descripción, raza, colores, coordenadas,
  imágenes ni cuerpos de mensajes.

Indicadores descartados por falta de respaldo en el dominio:
- "Mascotas encontradas": el cierre no se verifica.
- Mapas de calor: requieren coordenadas privadas.
- Reaperturas: Reports no reabre.
- Expiración automática: Reports solo oculta por `validUntil`.

## 2. Arquitectura

Hexagonal, como el resto de servicios (`docs/hexagonal-architecture.md`):

```
adapter/in/kafka   ReportEventListener → ReportEventTranslator → ProjectReportEventUseCase
                   QuarantineRecoverer, PartitionRecovery, FailureClassifier, KafkaEventLogReader
adapter/in/web     IndicatorController, QuarantineController, ApiExceptionHandler (RFC 7807, español)
application        ReportProjectionService, IndicatorService, QuarantineRepairService + puertos
domain             ReportFacts, ProjectionPolicy (versiones/orden/conflictos), categorías, IndicatorQuery
adapter/out/persistence  JDBC: facts, inbox, cuarentena, cobertura, lector de indicadores, UnitOfWork, retención
config             composición, Kafka, seguridad, OpenAPI
```

Patrones usados:

| Patrón | Dónde |
|---|---|
| Pub-Sub | Grupo `analytics-service` sobre `reports.events` |
| Idempotent Consumer | Inbox `processed_event` por `eventId` |
| Repository | `ReportFactsStore` |
| Adapter | Traductor v1/v2 y adaptadores JDBC |
| CQRS | Escritura = proyección por evento; lectura = agregados SQL de solo lectura sobre la proyección |
| Unit of Work | `UnitOfWork` |

No se usa Strategy, outbox ni contadores incrementales. Analytics no lee la base de Reports ni
llama a su REST.

## 3. Contratos consumidos

| Dato | v1 (lo que Reports emite hoy) | v2 (propuesta de HM-39, **no aprobada**) |
|---|---|---|
| tipo, especie, fecha de creación | `ReportCreated` | Created/Updated/Snapshot (`report`) |
| sexo, tamaño, edad, localidad, vigencia | — | `report` |
| cambios de categoría | **no** (`ReportUpdated` solo trae ids) | sí, con `aggregateVersion` |
| cierre y motivo | `ReportClosed.reason` | `ReportClosed.reason` + versión |
| hora del cierre | **no** | solo en un Snapshot de un reporte cerrado (`updatedAt`) |
| orden | ninguno | `aggregateVersion` |

`occurredAt` del sobre es la hora de **publicación** del outbox, no la de negocio. Nunca se usa como
hora de creación ni de cierre.

Limitaciones con v1:
- Sin localidad ni atributos: aparecen en `UNKNOWN`.
- Una corrección de especie no se ve.
- No hay tiempos de resolución.
- `dataQuality.minimalDataReports` lo indica.

Fixtures: copias locales en `src/test/resources/contracts/reports` (v1 y propuesta v2), sin tocar
`contracts/`.

Propuestas para HM-41 (no aplicadas unilateralmente):
1. Agregar `closedAt` (y opcionalmente el objeto `report`) a `ReportClosed` v2. Sin eso, el tiempo
   de resolución solo existe si Reports publica un Snapshot tras el cierre.
2. Mantener `aggregateVersion` monotónico por reporte y emitir Snapshots al hacer backfill.
3. Audiencia `analytics-service` en Keycloak (ver §5).

## 4. Consistencia

- **Una transacción por evento**, con estos pasos:
  - cobertura;
  - bloqueo consultivo del reporte (`pg_advisory_xact_lock` sobre su UUID), sin filas provisionales;
  - comprobación del inbox y decisión;
  - upsert de la fila (`INSERT … ON CONFLICT DO UPDATE`) e inserción del inbox.

  Un fallo no deja filas vacías en `report_fact`; además lo impide un `CHECK`. Después se
  confirma el offset (`AckMode.RECORD`).
- **Caída entre commit de BD y commit de offset**: el evento se redelivera y el inbox lo marca
  `DUPLICATE` (probado rebobinando el grupo completo).
- **Versiones**: dos pistas independientes, atributos y ciclo de vida.
  - Versión menor → `STALE`.
  - Misma versión e igual contenido → `UNCHANGED`.
  - Misma versión y distinto contenido → `CONFLICT` a cuarentena; la fila queda intacta.
  - En la misma versión, un Snapshot cerrado aporta `closedAt` al cierre ya conocido.
- **Fuera de orden**: un cierre que llega antes que la creación se conserva, y la creación completa
  los atributos.
- **v1 frente a v2**: v1 solo rellena lo desconocido; nunca sobrescribe datos v2. Una creación v1
  nunca reabre un cierre.
- **Fallos transitorios** (BD caída, errores inesperados):
  - Reintentos exponenciales acotados (8 por defecto).
  - Después se **pausa solo la partición** (2 min) sin confirmar el offset, y se reanuda.
  - Las demás particiones siguen.
- **Fallos permanentes** (JSON inválido, valores fuera de contrato, esquema desconocido):
  - Se guardan en cuarentena: topic, partición, offset, `eventId` y `reportId` (solo si son UUID
    canónicos), motivo, tamaño y SHA-256. **Nunca se guarda el cuerpo.**
  - Los `CONFLICT` también guardan SHA-256, `eventId`, `reportId` y `aggregateVersion`.
  - Después se confirma el offset y la partición continúa.
- **Reparación** (`ADMIN`). `retry` relee el evento de Kafka por coordenadas y comprueba, en orden:
  - Entrada sin SHA-256 → `UNVERIFIABLE`. Nunca se reprocesa; solo `discard`.
  - Kafka ya no retiene el offset (retención, offset fuera de rango) → `NOT_RETAINED`.
  - Bytes distintos en el offset (p. ej. tópico recreado y offset reutilizado) → `HASH_MISMATCH`.
  - `eventId`, `reportId` o `aggregateVersion` distintos de los guardados → `IDENTITY_MISMATCH`.
  - Sigue rechazado → `STILL_REJECTED`.
  - Si no, se aplica con las reglas de un evento vivo (idempotente) → `REPROCESSED`.
  - Kafka caído o sin respuesta a tiempo → 503 controlado; la entrada queda `OPEN`.
- **Logs**: nunca se registran cuerpos ni fragmentos.
  - Las excepciones de parseo no conservan la causa de Jackson.
  - El formateador de registros de spring-kafka imprime solo `topic-partición@offset`.
  - PostgreSQL no devuelve el detalle de valores en errores (`logServerErrorDetail=false`).
  - Una prueba con un valor sensible sintético comprueba que no aparece en la salida.
- **Lecturas**: el dashboard se lee en una sola transacción `REPEATABLE READ` de solo lectura.

## 5. API

| Método | Ruta | Rol |
|---|---|---|
| GET | `/api/analytics/reports/summary` | USER, ORGANIZATION, ADMIN |
| GET | `/api/analytics/reports/distribution?dimension=` | USER, ORGANIZATION, ADMIN |
| GET | `/api/analytics/reports/trend?granularity=DAY\|WEEK\|MONTH` | USER, ORGANIZATION, ADMIN |
| GET | `/api/analytics/reports/dashboard?granularity=` | USER, ORGANIZATION, ADMIN |
| GET | `/api/analytics/admin/quarantine?status=OPEN&limit=50` | ADMIN |
| POST | `/api/analytics/admin/quarantine/{id}/retry` | ADMIN |
| POST | `/api/analytics/admin/quarantine/{id}/discard` `{ "note": "…" }` | ADMIN |
| GET | `/actuator/health`, `/health/readiness`, `/health/liveness`, `/actuator/info`, `/v3/api-docs` | público |
| GET | `/actuator/health/consumer`, `/actuator/metrics` | ADMIN |

Parámetros comunes:
- `from`/`to`: ISO, meses completos (`from` el día 1 y `to` el último día). Por defecto, el mes
  actual y los dos anteriores. Máximo 1098 días; con DAY, hasta 400.
- `type`, `species` y `locality` (≤100 caracteres): un solo valor cada uno. Vacío, repetido o
  desconocido → 400.

Errores RFC 7807 en español (`application/problem+json`), documentados en OpenAPI por operación:
400 consulta o parámetro, 401, 403, 404/409 cuarentena, 503 BD o Kafka no disponibles. La supresión
por privacidad no es un error: responde 200 con `privacy.suppressed=true`.

OpenAPI: `contracts/openapi/analytics-service.json`. `ApiSecurityIT` genera la especificación en
`target/openapi/analytics-service.json` y **falla si difiere** del contrato versionado, sin tocarlo.
Para cambiar el contrato hay que revisar el diff y copiarlo deliberadamente.

Seguridad: el mismo issuer y JWKS de Keycloak que Reports; `sub` debe ser UUID. Los indicadores no
son públicos, porque motivos de cierre, retiros y tiempos no aparecen en la API pública de Reports.

**Dependencia de audiencia**: Keycloak solo emite hoy la audiencia `reports-service`. Por eso
`OIDC_AUDIENCES` acepta temporalmente `analytics-service,reports-service`. Cuando Identity agregue
el mapper de audiencia `analytics-service`, debe quedar `OIDC_AUDIENCES=analytics-service`.
Analytics no modifica el realm.

## 6. Persistencia

PostgreSQL exclusivo, compatible con RDS 16, con Flyway `V1__create_analytics_projection.sql`:

| Tabla | Contenido |
|---|---|
| `report_fact` | Una fila por reporte: categorías, localidad (visible y clave normalizada), fechas, estado, motivo, `closed_at` y versiones de atributos y ciclo de vida. Índices por creación, tipo+especie+creación, localidad+creación y cierre. |
| `processed_event` | Inbox por `eventId`, con resultado y coordenadas |
| `quarantined_event` | Cuarentena sin cuerpos; única por (topic, partición, offset, motivo) |
| `source_coverage` | Primer y último offset proyectado por partición |

Retención (`RetentionJob`, 03:30 diaria): inbox 30 días, cuarentena resuelta 30 días, abierta 90.
Purgar el inbox es seguro porque las versiones siguen descartando eventos viejos. Los v1 sin
versión vueltos a entregar después de 30 días se resuelven por igualdad de contenido.

No se creó infraestructura AWS. Para QA/PROD se propone una base `analytics` y un usuario propio en
la instancia RDS existente (decisión de HM-37/Codex).

## 7. Reconstrucción (replay)

1. Crear una base vacía.
2. Arrancar con un **grupo nuevo** (`ANALYTICS_CONSUMER_GROUP=analytics-service-rebuild-<fecha>`),
   que lee desde `earliest`.
3. Esperar lag 0, comparar `/dashboard` y cambiar el tráfico.

`ReportProjectionIT` prueba que el replay completo produce agregados y filas idénticos.

Para promover una reconstrucción, comprueba los offsets del broker y la integridad
de la proyección. `dataQuality.historyFromBeginning` requiere offset inicial cero
y continuidad observada. Los snapshots de Reports recuperan el estado actual.
El historial descartado sigue incompleto. Consulta el [runbook de HM-42](hm-42-event-recovery.md).


## 8. Integración local

```bash
# pruebas (unitarias + integración con Testcontainers PostgreSQL 16 y Kafka 3.9.0)
npx nx run analytics-service:test          # o: cd services/analytics-service && ./mvnw -B verify
npx nx run analytics-service:test-unit
npx nx run analytics-service:build
# stack local independiente: BD 127.0.0.1:5436, Kafka 127.0.0.1:9096, API 127.0.0.1:8484
npx nx run analytics-service:serve         # docker compose … up -d --build --wait
npx nx run analytics-service:stop
# prueba de carga k6 (50 VUs, 2 min) con token firmado localmente y 5000 reportes sintéticos
npx nx run analytics-service:test-load
```

`serve` valida el JWT contra Keycloak en `host.docker.internal:8180`. Para leer los eventos reales
de Reports localmente, apunta `KAFKA_BOOTSTRAP_SERVERS` al Kafka del stack raíz.

### Bloques compartidos propuestos (no aplicados, para evitar conflictos con HM-39)

**Root `compose.yaml`**, tras fusionar HM-39:

```yaml
  analytics-db:
    extends: { file: services/analytics-service/compose.yaml, service: analytics-db }
    ports: !override ["127.0.0.1:${LOCAL_ANALYTICS_DB_PORT:-5436}:5432"]
  analytics-service:
    extends: { file: services/analytics-service/compose.yaml, service: analytics-service }
    environment:
      KAFKA_BOOTSTRAP_SERVERS: kafka:9092
      OIDC_JWKS_URI: http://keycloak:8080/auth/realms/huellamap/protocol/openid-connect/certs
    ports: !override ["127.0.0.1:${LOCAL_ANALYTICS_PORT:-8484}:8080"]
    depends_on:
      analytics-db: { condition: service_healthy }
      kafka: { condition: service_started }
```

**`scripts/local-task.mjs`**: no es necesario. Los targets Nx usan
`services/analytics-service/scripts/maven.mjs`. Si se prefiere centralizar, se agregan los casos
`analytics-build` y `analytics-test` con el mismo cuerpo que `reports-*`.

**`.gitignore`**: aplicado, con texto idéntico al de HM-39. La regla `out/` ignoraba
`adapter/out` y `port/out` de los servicios Java. Si ambas ramas se fusionan, git combina la misma
línea sin conflicto.

## 9. Pruebas

| Tipo | Cobertura |
|---|---|
| Unitarias (73) | Versiones, orden y conflictos; traductor v1/v2; categorías; política de privacidad (cohorte, meses pequeños, diferencias por filtros, supresión complementaria, meses completos); indicadores (retención coherente, localidades pequeñas sin nombre, tendencia); reparación (hash distinto, identidad o versión distinta, sin huella, no retenido, Kafka caído, reparación válida); recuperador (claves no UUID); JWT y roles |
| Integración (`ReportProjectionIT`, 9) | ~190 reportes contra un modelo esperado independiente que reimplementa la privacidad. Cubre: resumen, distribuciones y tendencia con valores retenidos; 100 combinaciones tipo × especie × localidad (Tumbaco incluida), publicadas solo si ninguna diferencia aísla < k; Tumbaco suprimida para ORGANIZATION y ADMIN en todos los endpoints; ruido y redelivery sin efecto; creación en < 10 s; un valor sensible sintético ausente de logs, BD y API; reparación `HASH_MISMATCH`, `NOT_RETAINED`, `UNVERIFIABLE`, `STILL_REJECTED` y `REPROCESSED`; `dataStatus.complete=false` con cuarentena abierta; sin filas provisionales; replay idéntico |
| Integración (`ConsumerFailureIT`, 1) | Fallo de BD: el registro bloqueado y el siguiente de su partición no se confirman ni proyectan durante varios ciclos de pausa, mientras la otra partición avanza 4 offsets. Tras recuperarse, ambos se procesan una sola vez |
| Integración (`ApiSecurityIT`, 8) | 401/403 por rol; health; aviso, privacidad y `dataStatus` en cada respuesta; ADMIN también suprimido; `historyFromBeginning` frente a `currentIntegrity`; 400 por meses parciales y filtros vacíos o repetidos; errores documentados; comparación del OpenAPI con el contrato |

Requisito de carga obligatorio (revisado por el owner en HM-38; `tests/load/analytics-api.js`, perfil
por defecto): 50 VUs, 2 min, 5000 reportes, 1 s de pausa entre peticiones (uso real de un
dashboard), p95 < 1000 ms, errores HTTP < 1 % y checks > 99 %. TLS, autenticación, autorización,
k-anonimato y anti-differencing se mantienen igual.

El perfil agresivo original (sin pausa, p95 < 500 ms) queda como prueba de estrés opcional
(`PROFILE=stress`), no como gate de release. Ese objetivo **no** se alcanzó en el runner de CI:
en la medición aislada del QA Candidate se obtuvieron 15.597 peticiones con p95 > 500 ms y
PostgreSQL al ~310 % de CPU. Un intento de optimizar el SQL (#107) empeoró el resultado
(3.524 peticiones, p95 2,62 s) y fue revertido.

Medición local histórica con el perfil agresivo (k6, 50 VUs, 2 min, 5000 reportes vía Kafka,
con la política de privacidad activa; equipo de desarrollo, no CI):

| Medida | Valor |
|---|---|
| Peticiones | 39.186 (358,8/s) |
| Latencia | p95 263,5 ms; mediana 148,9 ms; máximo medido 598 ms |
| Fallos | 1 (0,003 %): un timeout de 10 s del cliente k6, sin errores en los logs del servicio |
| Supresión | Ninguna consulta de la mezcla quedó suprimida |

## 10. Pendiente fuera de alcance

- HM-41: aprobar v2 y `closedAt`, habilitar el productor de Reports.
- Identity: audiencia `analytics-service`.
- HM-37/Codex: infraestructura QA/PROD (base en RDS existente, task ECS, SSM, workflows).
- Integración en el compose raíz tras fusionar HM-39.
