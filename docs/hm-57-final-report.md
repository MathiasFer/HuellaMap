# HM-57: informe final de validación de la infraestructura

Sesiones A y B, 2026-12-24 (UTC-5), cuenta de QA 612504579039. Versión `qa-b6d3662564fd-49600693576-1`.
El detalle de cada sesión está en [hm-57-reconstruction-validation.md](hm-57-reconstruction-validation.md).

**Conclusión.** QA se destruyó cuatro veces y se reconstruyó tres sin perder datos. **El ciclo de vida no se declara operativo y el issue #195
sigue abierto:** ninguna reconstrucción cumplió los 30 minutos, una comprobación quedó sin resolver y hay criterios sin validar.

## Operaciones

El resultado se mide con el objetivo vigente ese día: 30 minutos.

| Operación | Minutos | Objetivo | Recursos destruidos | Observación |
|---|---|---|---|---|
| `down` 1 | 30.4 | No cumple | 153 | Incluye encender RDS |
| `up` 1 | 42 | No cumple | | Se detuvo por un error de Terraform y continuó |
| `down` 2 | 17.2 | Cumple | 172 | Su respaldo contiene la diferencia del incidente |
| `up` 2 | 52.8 | No cumple | | Detenido por la comprobación de integridad; incluye 11 de espera |
| `down` 3 | 31.5 | No cumple | 172 | Primera con la corrección del apagado |
| `up` 3 | 40.0 | No cumple | | Una sola ejecución, sin fallos ni excepciones |
| `down` 4 | 29.2 | Cumple | 172 | QA queda destruida |

El tiempo de `up` 1 es el real. El archivo de progreso guarda 17.3, porque la herramienta aún no sumaba los intentos fallidos.

## Integridad de los datos

| Respaldo | Filas | Fotos | Restauración local | Restauración en AWS |
|---|---|---|---|---|
| `down` 1 | 4951 | 62 | 0 diferencias | `up` 1: 180 tablas, 0 diferencias |
| `down` 2 | 5035 | 64 | 0 diferencias | `up` 2: 179 tablas idénticas y **1 diferencia aceptada una vez** |
| `down` 3 | 5414 | 65 | 0 diferencias | `up` 3: 180 tablas, 0 diferencias, sin excepción |
| `down` 4 | 5626 | 66 | 0 diferencias | Todavía no se ha restaurado en AWS |

- **Fotos.** Las 62 del inicio siguen idénticas al final. El reporte y la foto creados en la sesión A se leyeron iguales tras `up` 2 y `up` 3.
- **Imágenes selladas.** Los seis digests son los mismos en la primera captura y en la última, y los cinco servicios los usaron en las tres
  reconstrucciones. No se compiló ninguna imagen.
- **Persistentes.** Entre la primera captura y la última no desapareció ni cambió la red, el volumen, los repositorios, el certificado ni los
  buckets. Solo cambiaron tres secretos que se regeneran por diseño.

## Incidente: servicios que seguían escribiendo

- **Qué pasó.** `up` 2 se detuvo antes de arrancar servicios. En `keycloak.jgroups_ping`, el volcado tenía una señal de vida 60 segundos
  posterior a la del snapshot.
- **Causa.** `down` daba por detenida una tarea cuando ECS dejaba de quererla, pero sus contenedores siguieron vivos unos 5 minutos.
- **Alcance.** No se perdió nada. Un reporte creado en ese intervalo sí podría haber quedado en una sola de las dos copias.
- **Excepción.** Autorizada por el propietario solo para `up` 2 y ese respaldo, con los valores exactos y fuera del repositorio.
- **Corrección (`fe950f5`).** `down` espera a que todas las tareas estén en STOPPED, rechaza otras sesiones en las bases y solo después crea
  los snapshots.
- **Prueba de regresión.** `test_a_teardown_waits_for_the_tasks_that_are_still_stopping` falla con el código anterior. Otra prueba usa un
  PostgreSQL real con una sesión abierta.
- **Confirmación en AWS.** `down` 3 guardó esa tabla vacía, como corresponde a un apagado limpio, y `up` 3 restauró todo sin excepciones.

## Comprobaciones funcionales

| Comprobación | `up` 1 | `up` 2 | `up` 3 |
|---|---|---|---|
| Servicios, digests, secretos, DNS, HTTPS y certificado | Pasa | Pasa | Pasa |
| Kafka, Elasticsearch y n8n (12) | Pasa | Pasa | Pasa |
| Balanceadores y storage broker | Pasa en la 2.ª captura | Pasa en la 2.ª captura | **SIN RESOLVER** |
| E2E de API y navegador | Pasa | Pasa | Pasa |
| E2E de integración con Analytics | **No ejecutado** | Pasa en la 2.ª ejecución | Pasa |
| Carga: 20 usuarios, 60 s | 0 errores, p95 657 ms | 0 errores, p95 690 ms | 0 errores, p95 617 ms |

- **Sin resolver, no cuenta como superada.** La captura de `up` 3 encontró una tarea antigua de Analytics todavía desconectándose
  (`draining`) junto a la nueva (`healthy`). En los otros ciclos el mismo estado desapareció al repetir la captura. En `up` 3 no se repitió, para
  empezar antes `down` 4, así que no hay evidencia de que terminara bien.
- **Analytics en `up` 2.** La primera ejecución falló porque la prueba no pulsaba "Confirmar acceso", un paso previsto en la web. Se corrigió
  la prueba (`adf6d94`) sin quitar comprobaciones.
- **Rol ORGANIZATION.** Asignado solo a `hm57-e2e-org-9d7cfd`; 106 elementos comparados, 0 cambios. El administrador temporal se borró y ya no
  pudo entrar. El rol sobrevivió a `down` 3 y `up` 3.
- **Bloqueo.** Durante `down` 3, `ready` y `up` se negaron. `ready --minutes 230` se negó por falta de tiempo.

## Tiempo de `up` por etapa

Sin interrupciones serían unos 37, 39 y 40 minutos. Restaurar RDS ocupa entre 10.6 y 12.5.

| Mejora, sin implementar ni medir | Ahorro posible | Riesgo |
|---|---|---|
| Crear los balanceadores de los servicios mientras se restaura RDS | 3 a 4 min | Bajo |
| Arrancar el servidor de datos mientras se restaura RDS, con n8n parado | 4 a 6 min | Medio: cambia el orden que protege los datos |
| Acortar la desconexión de los balanceadores | Unos 4 min de `down` | Bajo sin tráfico |

## Criterios que faltan

Los criterios se [revisaron el 2026-12-24](hm-57-acceptance-criteria.md), después de estas sesiones. Los resultados de arriba no cambian.

**Bloquean el cierre de #195**

1. Dos ciclos consecutivos posteriores a la revisión: `up` en 45 minutos o menos, `down` en 35 o menos, 0 diferencias y todas las
   comprobaciones superadas. No hay ninguno. Se harán durante sesiones normales de desarrollo.
2. Revisión técnica independiente de la evidencia ([guía](ephemeral-qa-review-handoff.md)).
3. Rollback real entre dos versiones selladas después de la separación. Necesita antes la [promoción a `qa`](qa-promotion.md).

**Trasladados, todavía sin validar**

- Bastión: HM-56 (#194).
- Dominio universitario: issue propio (#224), a la espera de una autorización externa de DNS.

**Issues cerrados con criterios sin cumplir o sin probar en AWS**

- HM-50 (#188): el dominio universitario no se validó. Nada programa un respaldo mientras QA está encendida; solo se hace al destruirla.
- HM-51 (#189): `up` no cumplió 30 minutos y `down` los cumplió en 2 de 4.
- HM-55 (#193): la interrupción de un `down` y el aviso por webhook solo se probaron en local.

**Tareas posteriores, no bloquean**

- Optimizar `up` hacia 30 minutos.
- Interrumpir un `down` en AWS (opcional en el issue) y vivir el final real de una sesión.
- Activar en GitHub el E2E de integración: hoy `QA_LIVE_INTEGRATION_E2E` no está definida, así que Deploy QA lo omite.
- Decidir cuántos respaldos y snapshots conservar: hay 6 de RDS y 5 de disco.
- Leer el saldo real. Los costos, entre 2.2 y 3.5 USD por las dos sesiones, son estimados.

**Corregido después de las sesiones, sin probar en AWS**

- La captura espera hasta 8 minutos a las tareas que se retiran y solo pasa cuando no queda ninguna. Cualquier otro estado falla en el acto.
  Esto no resuelve la captura de `up` 3, que sigue sin evidencia.

## Evidencia

Está fuera del repositorio, en el equipo del propietario. Las capturas guardan huellas de los secretos, nunca sus valores. Cada respaldo está
cifrado, con copia en S3. Inicio del SHA-256 de cada captura:

| Archivo | SHA-256 |
|---|---|
| `capture-start.json` | `c99d32a14cf8445b` |
| `capture-separated.json` | `9da92711cce569c6` |
| `capture-down-1.json` | `6b03159d3d47a184` |
| `capture-up-1-stable.json` | `fe2ffc332c0257a8` |
| `capture-down-2.json` | `0ff1879a9d5fd9a5` |
| `capture-start-b.json` | `4a522ad12739adfb` |
| `capture-up-2.json` | `c93d5587885e7a2a` |
| `capture-up-2-stable.json` | `139f568d07d330bb` |
| `capture-down-3.json` | `7ff0236c4db0732d` |
| `capture-up-3.json` | `8af0ab81261dbf93` |
| `capture-down-4.json` | `5ae99b76afdb060c` |
