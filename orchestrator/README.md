# Orquestador (simulación)

Decide qué agente/modelo **se usaría** para un encargo. No lanza nada, no usa red ni credenciales. Python 3.11, solo librería estándar.

Para preparar encargos reales, ver [docs/dispatch.md](../docs/dispatch.md#preparar-un-encargo).

## Uso

```bash
python -m orchestrator tarea.json [--attempts intentos.json] [--catalog catalogo.json]
python -m unittest discover -s tests/orchestrator -v
```

Salida: traza JSON. Código 0 = ruta seleccionada, 2 = bloqueado, 1 = entrada ilegible.

`tarea.json`:

```json
{"id": "T-1", "type": "development", "difficulty": "medium", "risk": "low",
 "context": "small", "urgency": "normal", "required_capabilities": ["code"],
 "acceptance_criteria": ["pruebas en verde"]}
```

`intentos.json`: `[{"route_id": "claude-code-balanced", "outcome": "tests_failed"}]`

## Reglas

- **Nivel mínimo**: el más alto entre los exigidos por tipo, dificultad y riesgo.
- **Elegibilidad**: ruta `verified`, disponible, con cuota no agotada, coste incremental exactamente 0, y que cubra tipo, capacidades, contexto y nivel. No hay opción para autorizar pagos en esta fase.
- **Orden**: preferencia de agente por tipo, después nivel más bajo, `cost_rank` e `id`.
- **Escalada**: `tests_failed`, `insufficient_quality` y `complexity_detected` suben de nivel. `quota_exhausted` (igual que `quota: exhausted` en el catálogo, descarta todo el `quota_pool`) y `model_unavailable` buscan alternativa. No se repite una ruta y hay un máximo de intentos (la tarea solo puede reducirlo).
- La política y las rutas están en `catalog.json`.

## Estado de las capacidades declaradas

Procede de lo indicado en la issue #3; no se ha vuelto a comprobar contra ningún proveedor.

| Ruta | Estado |
|---|---|
| `claude-code-balanced` (mecánicas, desarrollo) | verificada (piloto #1) |
| `codex-review` | verificada (revisión de PR #4) |
| `codex-cloud-dev` | parcial: lanzamiento manual |
| `chatgpt-coordination` | parcial: sin invocación automática validada |
| `claude-code-light`, `claude-code-high` | pendientes |

Con este catálogo, depuración, investigación, planificación, arquitectura, pruebas y todo lo de dificultad o riesgo alto quedan **bloqueados** de forma deliberada.

## Limitaciones

- `tier`, `cost_rank` y `max_context` son supuestos de política, no mediciones.
- Cuota no observable: `unknown` se admite porque `allow_unknown_quota` es `true`, y queda registrado en la traza.
- `model: null` significa identificador no verificado. El modelo efectivo y las métricas son siempre `null`.
- La tarea llega ya clasificada; `urgency` y los criterios de aceptación se registran pero no alteran la selección.
- El historial de intentos lo aporta quien llama; no hay persistencia.
- Fuera de esta fase: despacho real, adapters, privacidad, excepciones justificadas, benchmarks, descubrimiento periódico, extensiones y Kaggle.

## Fase 2A — TaskSpec y compilador de prompts

`compile_prompt(spec, claude_available=..., limits=Limits())` valida y compila localmente. No despacha nada.

- **Límites**: como máximo 50 turnos, 14.400 segundos y 3 iteraciones de ejecución (`max_iterations`: un intento y dos correcciones). Las 2 revisiones del prompt se cuentan aparte. Quien llama puede bajarlos con `Limits`, nunca subirlos; la tarea no puede cambiarlos. Cero y negativos se rechazan.
- **Roles**: Claude Code ejecuta siempre el desarrollo y Codex revisa. Si Claude Code no está disponible, se bloquea. `fallback_policy` solo admite `block` o `escalate-to-dot`; ninguna sustituye de agente.
- **Destinatario**: `Result.recipient` y la sección `Recipient` del prompt: `claude-code` en desarrollo, `codex` en revisión; `None` si se bloquea. Dot coordina.
- **Reversibilidad**: obligatoria: `reversible`, `partially-reversible` o `irreversible`. Solo se clasifica; no autoriza ni impide nada.
- **Contexto**: admite saltos de línea y tabuladores; el resto de campos no. JSON y el prompt delimitan datos, no imponen seguridad.
- **Modelo preferido**: opcional e informativo; debe pertenecer al agente asignado (`claude-*` en desarrollo, `gpt-*` o `codex-*` en revisión). No se comprueba que exista.
- **Costes**: estimado y real por proveedor (`anthropic`, `openai`), en céntimos. `null` = desconocido. `actual_cents` y `budget.api_used_cents` son histórico ya incurrido y pueden ser mayores que 0. No autorizan gasto nuevo: `estimated_cents`, `budget.api_budget_cents` y `budget.additional_usage_cents` mayores que 0 se rechazan.
- **Artefactos**: `artifact_references` son textos opacos; no se abren, resuelven ni verifican.

`router.py` y `catalog.json` (Fase 1) todavía listan a Codex como preferencia secundaria de desarrollo. Hoy su ruta de desarrollo es `partial` y no se selecciona, pero la garantía de no sustitución solo la impone el compilador. Ver las condiciones de Fase 2B.

### Condiciones para Fase 2B

Nada de esto está implementado: un `compile_prompt` correcto **no autoriza el despacho**.

- El despachador debe bloquear y escalar a Dot si algún coste o cuota relevante es `null` o no se puede comprobar.
- Debe bloquear ante un incidente de gasto (coste real mayor que 0 no previsto, uso adicional o exceso sobre la suscripción) hasta que el propietario lo revise. El compilador admite ese histórico y no detecta incidentes.
- El agente elegido por el router debe coincidir con `Result.recipient`; si no, se bloquea. Una ruta Codex nunca sustituye automáticamente a Claude Code en desarrollo.
- Debe contar las iteraciones y detenerse en `max_iterations`.

### Seguridad de rutas: limitaciones

`allowed_paths` y `excluded_paths` se validan solo como texto (subárboles literales relativos al repositorio). No se consulta el sistema de archivos, por lo que **no** se detecta:

- enlaces simbólicos o duros, submódulos o montajes que salgan del árbol permitido;
- sistemas sin distinción de mayúsculas (`src/Private` esquiva la exclusión `src/private`);
- alias de Windows (puntos finales, nombres cortos, nombres reservados);
- cambios entre la validación y el uso (TOCTOU);
- accesos hechos por `verification_commands`, por herramientas del agente o a través de `artifact_references`.

Un prompt no es un control de acceso.

### Controles obligatorios para futuros adaptadores

1. Resolver la ruta real de cada acceso y comprobar que sigue dentro de un subárbol permitido y fuera de los excluidos, comparando según el sistema de archivos.
2. Rechazar enlaces que escapen del árbol, submódulos no autorizados y cualquier acceso a `.git`.
3. Aislar la ejecución (contenedor o sandbox) con solo lo autorizado, en modo lectura para revisiones, sin red ni secretos salvo autorización.
4. Ejecutar `verification_commands` dentro del mismo aislamiento; son datos no confiables.
5. Partir de `base_sha` y, antes de aceptar el resultado, revisar el diff completo (incluidos renombrados, enlaces y modos) contra las rutas y permisos.
6. Aplicar `max_turns`, `max_iterations` y `timeout_seconds` desde fuera del agente.

## Fase 2B — motor de ejecución simulado

`Engine` es la entrada única: valida la `TaskSpec`, la compila, consulta al router y exige que ambos coincidan. **No hay adaptadores reales**: solo `FakeAgent` y `FakeVerifier`. No usa red, no gasta, no ejecuta `verification_commands` ni toca Git.

```bash
python -m orchestrator.demo                       # todos los escenarios
python -m orchestrator.demo --scenario ambiguous  # happy, repair, ambiguous, spend, no-claude
```

Las aprobaciones de la demo son simuladas.

### Estados

`queued → specified → prompt_validated → awaiting_approval → dispatched → running → verifying → review → completed`

- Terminales: `completed`, `blocked`, `failed`, `cancelled`. Una tarea terminal no se reabre; hace falta otro `task_id`.
- `dispatch_unknown`: el envío fue ambiguo. No se reintenta. `reconcile` pregunta al proveedor: si el job existe, se continúa; si confirma que no, la ejecución vuelve a pedir aprobación y la revisión se bloquea; si no responde, no cambia nada.
- Una reparación vuelve a `awaiting_approval` conservando la aprobación; `dispatch` la revalida. Máximo un intento y dos reparaciones. Un resultado o feedback repetido bloquea.
- Las tareas de tipo `review` terminan tras la verificación; las de desarrollo necesitan además la revisión de Codex con evidencia.

### Aprobación

Siempre es necesaria. Se liga a un digest de `task_id`, fingerprints de ejecución y revisión, agente, rutas del router, alcance, SHA y presupuesto. Si algo cambia, deja de valer. Como la cuota no es observable, exige `accept_unknown_usage`. El riesgo `critical` o la reversibilidad `irreversible` exigen además una persona y `authorize_high_impact`. Sin `operators` (solo simulación) el motor **no autentica** a quien aprueba: confía en el llamador. Ver Fase 2C.

### Reinicio y concurrencia

El intento se guarda en SQLite antes de llamar al adaptador, con clave única y control de versión. Tras un reinicio, `recover` convierte un envío interrumpido en `dispatch_unknown`; úsalo solo si ningún otro proceso está enviando esa tarea. `advance` y `run` continúan desde el estado guardado. No se promete exactly-once frente a un proveedor externo.

### Costes e incidentes

El importe observado (`actual_cents`) se guarda aparte del consumo de suscripción y de las estimaciones; `null` = desconocido. Un importe mayor que 0 crea un incidente, bloquea la tarea y **bloquea toda activación nueva** hasta que una persona lo reconozca. El reconocimiento vale solo para el importe visto (`acknowledge_incident(..., actual_cents=...)`): si el gasto del intento sube, el incidente se reabre y vuelve a bloquear; repetir el mismo importe o uno menor no lo reabre. No autoriza gasto adicional. Una tarea cuya `TaskSpec` ya registra gasto se bloquea.

### Límite de la verificación local

`timeout_seconds` cubre también la verificación, y `verify_timeout_seconds` (60 s por defecto) la acota aparte. Un veredicto tardío se descarta y la tarea falla. Python no puede matar el hilo: un verificador real debe ejecutarse además en un proceso aislado que se pueda terminar.

### Supuestos y límites

- El router recibe `context` según su longitud: hasta 4.000 caracteres `small`, hasta 20.000 `medium`, más `large`.
- El router no escala de ruta entre reparaciones. La política de modelos sí: tras dos fallos pide Opus/high, y eso exige una aprobación nueva.
- Con el catálogo actual, el desarrollo de dificultad o riesgo alto o crítico queda bloqueado: faltan rutas `high` verificadas para Claude Code y para la revisión de Codex.
- El tiempo se mide desde el envío e incluye la verificación local.
- `max_turns` es un presupuesto por tarea: suma ejecuciones, reparaciones y revisión. Cada petición recibe lo que queda. Se comprueba también en informes `running`; un valor desconocido no cuenta como cero y, si un intento terminado no informó turnos, no hay más activaciones.
- Un resultado cuenta como tardío si el reloj, leído después de `poll`, supera el plazo; se conserva como evidencia.
- El bloqueo por incidente se comprueba en la misma transacción que reserva el envío. Se repite justo antes de llamar al adaptador; un incidente posterior a esa comprobación ya no detiene el envío.
- Una cancelación sin evidencia queda pendiente; `cancel` o `recover` la reintentan. No se da por cancelado nada que el adaptador no confirme.
- Turnos no informados bloquean. El control de rutas cambiadas se basa en lo que declara el adaptador: **no es un sandbox**.
- `sandbox`, `writable_paths`, `network` y `secrets` en `Request` son requisitos para adaptadores futuros; nada los impone todavía.
- La detección de secretos es heurística. La base de datos guarda la `TaskSpec` en claro y no está cifrada.
- No hay Prompt Critic ni ningún LLM en la orquestación.

## Fase 2C — política de modelos y puente inactivo

**Nada de esto se puede activar todavía.** No hay cliente HTTP, credenciales ni tareas Cloud configuradas. Diseño, bloqueos y pasos del propietario: [`docs/cloud-bridge.md`](../docs/cloud-bridge.md).

```bash
python -m orchestrator.bridge   # preflight local, sin red; termina con código 2 = bloqueado
```

- `model_policy.py`: elige familia y esfuerzo con reglas fijas a partir de `complexity`, `risk`, `traits` y los intentos fallidos. Nunca cambia de agente. `xhigh` exige `xhigh_justification`. La elección forma parte del digest: si cambia, la aprobación se invalida.
- `operators.py`: aprobaciones firmadas (HMAC), de un solo uso y con caducidad de una hora como máximo. Obligatorias con cualquier adaptador que no sea simulado.
- `bridge.py` y `bridge.json`: adaptadores para la tarea Cloud de Claude Code y la revisión de Codex en GitHub, desactivados. Solo funcionan con `Simulation` (`bridge_simulation.py`).
- `confirm_stopped`: si una tarea terminada puede tener un trabajo vivo, no se envía nada nuevo hasta que se confirme su parada o una persona lo compruebe en el proveedor.
- **Caducidad antes de la revisión**: si la aprobación vence con el trabajo ya hecho, la tarea espera en `review`, conserva el resultado y necesita otra aprobación (`approval_request` y `approve`). Una ejecución larga puede superar la hora de validez.
- **Bases anteriores (v1 y v2)**: sus informes no dicen a qué resultado se refieren. No se inventa la referencia: la tarea se bloquea y hace falta evidencia nueva con otro `task_id`. Lo que diga una revisión ya enviada se guarda como evento `unusable_review`.
