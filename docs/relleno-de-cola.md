# Relleno de la cola

```bash
python3 -m orchestrator.refill            # qué encolaría y por qué no el resto; no cambia nada
python3 -m orchestrator.refill --apply    # lo encola
```

Cuando la cola se vacía, toma los siguientes encargos de `orchestrator/backlog.json`, en su orden, cuenta las pruebas de `main`, los prepara con las reglas de siempre y los encola en un solo commit. El ejecutor los recoge en su siguiente turno.

**No inventa trabajo.** Cada encargo del archivo dice qué fase (P0 a P6) y qué parte del mandato cubre, y solo cuenta lo que ya está fusionado en `main`. Cuando quedan menos de cuatro, la respuesta lleva `write_more: true`: una sesión tiene que redactar más y subirlos en una PR.

## Cuándo no encola

| Motivo (`reason`) | Qué significa |
|---|---|
| `queue_has_work` | Aún hay encargos esperando |
| `merges_pending` | Hay cuatro encargos terminados sin fusionar |
| `monthly_limit` | Ya entraron 50 encargos en 30 días, contando mediciones |
| `quota`, `executor_paused`, `failure_untreated` | Cuota sin confirmar, dos fallos hoy o un fallo que `orchestrator.loop` no ha tratado |
| `main_ci_…`, `github_unreadable` | `main` no está en verde o GitHub no contesta |
| `backlog_empty`, `nothing_ready` | No queda nada, o nada puede entrar todavía |

Un encargo suelto se salta, sin frenar a los demás, si espera a otro (`after`), si una PR abierta u otro encargo toca sus archivos, si la preparación lo rechaza o si deja algún aviso: aquí nadie lo leería.

El tope de 50 sale del gasto: un encargo cuesta unos 17 minutos de GitHub. Cinco de su PR están medidos el 25/12/2026; los siete del ejecutor y los cuatro o cinco de `main` son estimación. Los límites son constantes del código y cambiarlos lo decide el propietario.

## Añadir encargos

Una entrada lleva `phase`, `covers` y `brief` (el formato breve de `prepare.py`, sin `baseline_tests`; si el encargo es difícil, `"complexity": "high"` lo lleva a Opus), y puede llevar `after`, `cli`, `never_echo` y `max_turns`. No puede tocar archivos que decide el propietario. Si crea un módulo, la PR del archivo de encargos dice quién lo arrancará (el ciclo, un agente, GitHub u otro módulo) y quien fusione el módulo lo conecta: el 26/12/2026 había 28 de 69 que no arrancaba nada. Antes de subirla, comprobar los casos de `cli` con una implementación de referencia propia, que no se publica.

## Estado

[Real] 25/12/2026: con la cola vacía encoló cuatro encargos; el ejecutor los hizo encadenados y los cuatro salieron bien a la primera (PR 124 a 127). Pasaron casi tres horas entre encolar y el primer resultado, por el retraso del horario de GitHub; una vez en marcha, unos dos minutos y medio por encargo. [Pendiente] Nada lo lanza solo: necesita una sesión o una tarea programada. Los hechos se quitan del archivo de encargos.

[Real] 26/12/2026, segunda tanda: uno bien a la primera (PR 139) y `v-claims-1` rechazado dos veces por un carácter no admitido o por no acabar en salto de línea. El ejecutor encoló la corrección solo, pero no podía salir bien: al agente nadie le decía esa regla. Dos fallos pausaron la cola hasta el día siguiente. Desde la PR 134 `prepare.py` se lo dice; `w-claims-2` lo comprueba.

El ejecutor los toma por orden alfabético, no por el del archivo. Si uno necesita a otro, se escribe en `after`.
