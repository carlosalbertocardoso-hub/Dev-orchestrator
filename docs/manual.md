# Manual de uso (v1)

**Mandato vigente (24/12/2026):** leer [AGENTS.md](../AGENTS.md) y CHECKPOINT DVS antes de operar. La ruta activa es la cola del ejecutor D1 ([d1-ejecutor.md](d1-ejecutor.md)). El ciclo por `/dispatch` que se describe en parte de este manual es una referencia histórica, suspendida. El propietario dio el 24/12 un permiso general para fusionar PR de desarrollo con CI verde, diff leído y sin fallos; permisos, seguridad, workflows, reglas y ejecutor se le siguen preguntando ([calidad.md](calidad.md)). Sin despliegue, gasto, instalaciones ni cambios de secretos o permisos sin su autorización.

## Quién hace qué

| Actor | Hace | No hace |
|---|---|---|
| Propietario | aprueba el digest (`ORCH_ARMED_DIGEST`), decide gasto, permisos, datos sensibles y merge | — |
| Dot (ChatGPT) | convierte la petición en un encargo breve o un plan y comenta `/dispatch` en la issue 19 | no ejecuta comandos |
| Sesión de Claude Code o Codex con `gh` | ejecuta el coordinador y publica la PR en borrador | no arma, no despacha, no fusiona |
| GitHub Actions | ejecuta Claude y verifica aislado | no escribe en ningún repositorio |
| Codex | revisa la PR sobre el SHA exacto | — |

La petición en lenguaje natural la traduce el coordinador; no hay intérprete automático. El contrato es el JSON de abajo, validado antes de gastar cuota.

## Un solo punto de entrada

```bash
python3 .github/pilot/coordinator.py plan PLAN.json        # reparte subtareas; marca lo que exige aprobación
python3 .github/pilot/coordinator.py prepare ENCARGO.json --checkout CLON --out DIR
python3 -m orchestrator.board                              # tablero de la cola D1: estado, turno, avisos y quién actúa (solo lectura)
python3 -m orchestrator.health                             # ¿está vivo DVS? qué está roto, parado o sin comprobar; con --private, también los registros privados
python3 .github/pilot/coordinator.py status                # concilia runs y PR desde GitHub
python3 .github/pilot/coordinator.py materialize TASK_ID --checkout CLON --publish
python3 .github/pilot/coordinator.py repair TASK_ID --out ENCARGO.json
python3 .github/pilot/coordinator.py enqueue DIR/TASK_ID.json   # cola del ejecutor D1, ver d1-ejecutor.md
python3 .github/pilot/coordinator.py capabilities --stale-days 30
```

- `PLAN.json`: `{"subtasks": [{"id", "kind", "data", "complexity", "risk", "traits", "actions", "category", "surface"}]}`. Tipos en `orchestrator/planner.py`. El plan devuelve modelo, esfuerzo, skills (máx. 2) y, para ML, CPU o GPU.
- `ENCARGO.json`: ejemplos en `orchestrator/prepared/`.
- `board` (con `--json` para otros programas) reúne cola, recibos, registro, PR y CI, y no escribe nada fuera del clon. Si un encargo no puede ejecutarse, muestra el código con el que el ejecutor lo saltaría. No ve `dvs-executor`: avisa cuando pasan dos horarios sin recibo, con dos horas de margen por los retrasos de GitHub. Una PR cuenta como revisada si Codex terminó sin hallazgos en ese commit o si la cuenta del propietario anotó `dvs-diff-read` para ese commit; esta segunda no es una revisión independiente.
- `python3 -m orchestrator.failures RECIBO --manifest ENCARGO` dice la causa de un fallo y si admite reparación. Lo que no reconoce es `unknown` y no se reintenta. No copia texto de la salida.
- `status` escribe `orchestrator/ledger.json`; confirma el cambio con git. Los logs de Actions caducan.

## Ciclo de un encargo

1. `prepare`. Lee `blockers` y `advice`. Incorpora el manifest a `.github/pilot/tasks/` mediante PR (Codex lo revisa como segunda opinión).
2. **Propietario:** comprueba cuota de Claude y uso extra desactivado, y crea la variable `ORCH_ARMED_DIGEST` con el digest.
3. Dot comenta `/dispatch TASK_ID DIGEST` en la issue 19. Hay un intento por tarea y digest.
4. `status` hasta que el run termine.
5. `materialize --publish`: sube la rama nueva, abre la PR en borrador y pide la revisión de Codex. Sin `--publish` solo confirma en local. Corregir solo hallazgos fundados.
6. **Propietario:** fusiona.

**Cola vacía:** `python3 -m orchestrator.refill` muestra qué encolaría y por qué no el resto; con `--apply` lo encola. [Detalle](relleno-de-cola.md).

**Encargos de la cola D1:** `python3 -m orchestrator.loop` muestra qué haría con cada fallo sin tratar; con `--apply` encola la corrección y guarda la decisión en `dvs-queue:decisions/ID.json`, en el mismo commit.

- Repara solo causas reparables, con el diagnóstico en el encargo nuevo: `ID-r1` y `ID-r2` como máximo. Si la causa se repite, para antes. Una cuenta de pruebas mal hecha se corrige una vez (`ID-n1`) y no gasta ronda.
- Cuota, entorno, aislamiento, falta de veredicto o causa desconocida no se reintentan: deja un informe de diez líneas como máximo.
- Un problema de cuota detiene todas las correcciones hasta `--clear ID`, que solo se usa cuando el propietario confirma la cuota. Desde el `CONTROL_SHA` que lo incluya, detiene también la cola del ejecutor, para que no gaste el nombre de los encargos siguientes; hasta entonces eso lo hace el propietario con `AUTO_ENABLED`.
- Con dos encargos distintos fallidos en el día (UTC; un encargo y sus correcciones cuentan como uno) la corrección queda en cola y el ejecutor no la toma hasta el siguiente. El ejecutor hace esta misma pasada tras cada fallo ([detalle](d1-ejecutor.md)); a mano sirve para revisar o para lo que quedó retenido.

**Ruta antigua** (suspendida). Si falla: `status` lo registra y `repair` crea un encargo nuevo (máximo dos) con archivos completos; como pide Opus, esta ruta ya no lo acepta y va por la cola. Si es ambiguo, no se reintenta.

## Qué tipos de cambio admite

Hasta dos archivos de texto, con su prueba: archivos nuevos, o modificación de archivos existentes nombrados y ligados a su contenido original. Proyectos Python (`unittest`) y Node/TypeScript (`node --test`). No toca workflows, pruebas existentes, dependencias, configuración, seguridad ni las políticas del propio orquestador (la lista exacta es `PROTECTED` en `dispatch.py`).

Lo demás (cambios grandes, interfaz, infraestructura, protegidos) no pasa por el dispatcher: se hace en una sesión de Claude Code o Codex iniciada por el propietario, con PR y revisión.

## Modelos, esfuerzo y consumo

- Desarrollo: `claude-sonnet-5-6`, esfuerzo `medium`; es el único perfil acreditado. Los encargos difíciles y las correcciones piden `claude-opus-5-6` con `high`. Cualquier otro requisito bloquea y se escala.
- Revisión: Codex (modelo no seleccionable ni observable).
- Lo determinista (conciliar, preparar, aplicar, comprobar) no usa LLM.
- Las actualizaciones devuelven solo los fragmentos cambiados (en el caso de `store.py` de la PR #31: 971 bytes frente a 15.859; ahorro de tokens sin medir).
- Ahorro en el run: contexto de 6 archivos como máximo, solo la herramienta `Read`, sin MCP ni sesión persistente, turnos por clase (5 a 8), tope `--max-budget-usd` (2.00, por los encargos con Opus; es una medida, no un cobro) y parada ante cuota agotada.
- Medido en tres runs: 13 turnos, 19.761 tokens de salida, 16.368 de lectura de caché, 0,35 USD **estimados** (no cargos), sin uso extra. `status` muestra los totales.

## Skills y herramientas

`python3 -m orchestrator.toolbox CATEGORÍA SUPERFICIE` devuelve como máximo dos skills aceptadas; cargar solo esas. Decisiones y motivos en [inventory.md](inventory.md). `debugging-method` y `web-checklist` no se instalan: son [depurar.md](metodos/depurar.md) y [revisar-web.md](metodos/revisar-web.md), copiados de terceros con su licencia. No instalar plugins ni hooks de terceros sin aprobar versión y alcance.

## Kaggle

Actions → *Kaggle connection diagnostic*: sin marcar `evaluate`, solo lee estado, cuotas y modelos; marcado, ejecuta una única evaluación sintética (bloqueada hoy, ver la matriz). *Kaggle compute pilot* solo se lanza a mano. CPU por defecto; GPU/TPU solo para datos públicos o sintéticos que lo aprovechen. Nunca hosting, endpoints ni CI. Sus condiciones no permiten un uso comercial ([detalle](computo-e-ia.md)).

## Propuestas de mejora

`python3 -m orchestrator.radar` muestra qué le falta a DVS, hasta tres propuestas listas y qué queda por investigar ([radar.md](radar.md)).

`python3 -m orchestrator.cycle REGISTRO.json` ordena lo que falta y dice la única cosa que toca hoy ([ciclo.md](ciclo.md)).

## Alcance por proyecto

Los encargos de otros repos siguen congelados, incluido `ibf-lead-lines-1`, aunque `status` lo muestre como `prepared`. Excepción: iClínicas está descongelado solo para actividad comercial y medición, sin modificar su repo, contactar clientes ni fijar precios sin autorización. Hasta Reyes: lista de 30 clínicas y 10 diagnósticos públicos, contactos existentes; entrega privada, no GitHub. Prospección desde 07/01/2027 solo autorizada; evaluación a final de mes.

La continuidad se registra en un solo comentario CHECKPOINT DVS de #35; la ejecución programada debe acreditar su escritura. No duplicar automatizaciones ni declarar autonomía por un plan.
