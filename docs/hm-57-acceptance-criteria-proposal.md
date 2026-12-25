# HM-57: propuesta de revisión de los criterios de aceptación

**Estado: borrador para revisión del propietario. No está en vigor** y el issue #195 no se ha modificado.

## Cambio

| | Vigente | Propuesto | Medido |
|---|---|---|---|
| Reconstrucción normal | 30 min | **45 min** | Unos 37 y 39 sin interrupciones (estimados) y 40.0 (`up` 3) |
| Respaldo verificado y destrucción | 30 min | **35 min** | 31.5 y 29.2 con el apagado corregido |
| Meta de optimización | | 30 min para ambos, no bloquea | |

**Motivo.** Restaurar RDS ocupa por sí solo entre 10.6 y 12.5 minutos, y esperar al apagado real añade unos 6 a `down`. Ese tiempo protege los datos.
**Margen.** Queda un 12 % sobre `up` 3 y un 11 % sobre `down` 3. Es poco para dos muestras: si los datos crecen, `down` puede volver a superarlo.

## Reglas

- **Sin efecto retroactivo.** Las operaciones del 2026-12-24 conservan su resultado con el objetivo de 30 minutos. Los dos ciclos que cierren
  #195 deben ejecutarse después de aprobar este cambio.
- **`up` 3 y `down` 4 no cuentan como ciclo completo**, aunque sus tiempos entrarían en los nuevos objetivos: la captura de los balanceadores
  quedó sin resolver.
- **Normal** significa sin fallos, reintentos ni excepciones. El tiempo se cuenta desde el primer intento, con las pausas incluidas.
- **La seguridad va antes que el tiempo.** Ninguna comprobación se omite para cumplir el objetivo.

## Texto propuesto para el issue

El issue exige documentación en inglés. Sustituye solo el requisito de tiempos y los dos primeros criterios; el resto no cambia.

> **Technical requirement:** Measure and record startup time and teardown-with-backup time for every cycle, from the first attempt and including
> retries. Targets are 45 minutes or less for a normal reconstruction and 35 minutes or less for a verified backup and teardown. 30 minutes for
> each remains an optimization goal and does not block acceptance.
>
> **Acceptance criteria:**
>
> * Two consecutive cycles, run after this revision, complete without failures, retries or exceptions, with reconstruction of 45 minutes or less and
>   verified backup and teardown of 35 minutes or less (timing table attached). If a target is missed, the cause and fix are documented and the
>   cycle repeated.
> * 0 data mismatches after restore in both cycles, without exceptions, and every check of the stable capture passed in both, including all load
>   balancer targets. A check that was not completed counts as not passed.

## Si se aprueba

1. Actualizar el texto del issue #195.
2. Cambiar el objetivo que imprime `validate_reconstruction.py summary`, hoy fijo en 30, sin alterar el resultado de las operaciones anteriores.
3. Actualizar [ephemeral-qa.md](ephemeral-qa.md) y la lista de comprobación.
