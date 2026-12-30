# HM-57: revisión de los criterios de aceptación

**Aprobada por el propietario el 2026-12-24 (UTC-5).** Se aplica a las operaciones posteriores. Ningún resultado anterior cambia.

## Qué cambia

| Criterio de #195 | Antes | Ahora | Estado |
|---|---|---|---|
| Reconstrucción normal | 30 min | **45 min** | Pendiente |
| Respaldo verificado y destrucción | 30 min | **35 min** | Pendiente |
| 30 min para ambos | Obligatorio | Meta de optimización, no bloquea | |
| Dos ciclos consecutivos | Sí | Sí, posteriores a esta revisión, sin fallos, reintentos ni excepciones | Pendiente: 0 de 2 |
| 0 diferencias tras restaurar | Sí | Sí, sin excepciones y con todas las comprobaciones de la captura superadas | Pendiente: 0 de 2 |
| Digests iguales a la versión sellada | Sí | Sin cambios | Se comprueba en cada ciclo |
| Certificado y HTTPS | Dominio universitario | Dominio operativo de QA | Se comprueba en cada ciclo |
| Dominio universitario | En #195 | [Issue propio (#224)](#traslados) | **Sin validar**, espera autorización externa |
| Bastión | En #195 | [HM-56 (#194)](#traslados) | **Sin validar**, no existe |
| Rollback real | Pedido por el propietario, sin constar en el issue | Criterio explícito | Pendiente: faltan dos versiones selladas compatibles |
| Revisión de la evidencia | De OpenCode | [Revisión técnica independiente](ephemeral-qa-review-handoff.md), con cualquier herramienta y por alguien distinto de quien implementó (cambio aprobado el 2026-12-28) | Pendiente |

**Motivo de los tiempos.** Restaurar RDS ocupa por sí solo entre 10.6 y 12.5 minutos, y esperar al apagado real añade unos 6 a `down`. Ese
tiempo protege los datos. El margen es poco para dos muestras: 12 % sobre `up` 3 y 11 % sobre `down` 3.

## Reglas

- **Sin efecto retroactivo.** Las operaciones del 2026-12-24 conservan su resultado con 30 minutos, también en el resumen de
  `validate_reconstruction.py`: aplica 45 y 35 solo a lo terminado después de la revisión.
- **`up` 3 y `down` 4 no cuentan como ciclo.** Son anteriores, y la captura de los balanceadores quedó sin resolver.
- **Normal** significa sin fallos, reintentos ni excepciones. El tiempo cuenta desde el primer intento, con las pausas incluidas.
- **La seguridad va antes que el tiempo.** Ninguna comprobación se omite para cumplir el objetivo.
- **Sin sesiones dedicadas.** Los ciclos se miden al empezar y terminar sesiones normales de desarrollo. Consecutivos significa que entre
  ambos no hay otro `up` ni `down`; pueden ser de días distintos.

## Traslados

- **Bastión → HM-56 (#194).** Recibe el criterio de #195: el acceso funciona después de cada reconstrucción sin cambios manuales. HM-56 ya pedía
  comprobarlo tras una; ahora se comprueba en dos seguidas. Session Manager no se presenta como equivalente.
- **Dominio universitario → issue propio (#224).** Reúne el criterio de #195 y el de HM-50 (#188), que se cerró sin validarlo. Necesita acciones
  de su administrador de DNS.
- Un traslado no es una validación: ambos siguen pendientes.
