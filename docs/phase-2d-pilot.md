# Piloto 2D: una comprobación real por GitHub Actions

Estado: **preparado, no ejecutado**. Workflow: `.github/workflows/claude-phase-2d-pilot.yml`. El puente de #12 sigue deshabilitado y sus diez controles siguen pendientes.

## Qué hace

1. Trabajo `verify`, **sin secretos**: exige que sea la primera ejecución, descarga el commit `0d85418e12af04f0fa6aa6ff3de685352901c3aa` de #12 y ejecuta su suite con Python 3.11; deben pasar las 171 pruebas.
2. Trabajo `pilot`, **sin ejecutar código del repositorio**: copia `orchestrator/bridge.json` y `orchestrator/bridge.py` a un directorio aparte, comprueba su tipo y su SHA-256, y borra el checkout antes de entregar el token. Claude lee esos dos ficheros y responde si el puente está deshabilitado y qué controles quedan pendientes. El workflow compara la respuesta con los valores esperados.

## Entrada

Solo `workflow_dispatch` en `main`, lanzado por el propietario. No admite texto libre.

| Campo | Valor obligatorio |
| --- | --- |
| `pilot_id` | `phase-2d-pilot-1` |
| `code_sha` | `0d85418e12af04f0fa6aa6ff3de685352901c3aa` |
| `budget_checked` | marcado |

Con cualquier otro valor los trabajos se omiten y no se consume la ejecución única.

## Salida

Una línea `PILOT_EVIDENCE {…}` en el log del trabajo `pilot` y el mismo JSON en el resumen de la ejecución. No se sube ningún artefacto ni se copia texto escrito por Claude. `null` significa no confirmado.

| Campos | Tipo |
| --- | --- |
| `pilot_id`, `run_id`, `workflow_sha`, `code_sha` | texto |
| `model_requested`, `effort_requested` | texto |
| `models_served`, `tools`, `quota_status`, `overage_status` | lista o `null` |
| `effort_effective` | siempre `null`: no es observable |
| `claude_code_version`, `api_key_source`, `permission_mode` | texto o `null` |
| `num_turns`, `duration_ms`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `permission_denials`, `mcp_servers`, `reads_observed`, `reads_out_of_scope`, `reads_confirmed` | número o `null` |
| `rate_limit_events` | número |
| `cost_usd_estimate` | número o `null`; estimación del cliente, no un cargo |
| `using_overage`, `answer_bridge_disabled`, `answer_pending_controls` | booleano o `null` |
| `view_intact` | booleano |
| `tests` | `{"python", "ran", "exit_code"}` |
| `result` | `passed` o `failed` |
| `failures` | lista de: `trace_invalid`, `claude_step_failed`, `init_unconfirmed`, `no_successful_result`, `wrong_answer`, `model_not_exact`, `permission_mode_unconfirmed`, `mcp_unconfirmed`, `tools_not_allowed`, `read_out_of_scope`, `reads_unconfirmed`, `read_result_invalid`, `permission_denied_or_unknown`, `turns_unconfirmed`, `auth_unconfirmed`, `quota_unconfirmed`, `extra_usage`, `tests_unconfirmed`, `view_changed` |

## Cuándo aprueba

Un dato obligatorio ausente o ambiguo hace fallar la ejecución. Solo aprueba si:

- hay un único `init` y un único resultado correcto, con entre 1 y 5 turnos;
- el único modelo observado es `claude-sonnet-5-6`, el modo es `dontAsk`, no hay MCP y las herramientas son `Read` y `StructuredOutput` (la que la CLI añade para la [salida estructurada](https://code.claude.com/docs/en/agent-sdk/structured-outputs));
- cada `Read` pedido tiene, con su mismo ID, un único `tool_result` sin error cuyo `filePath` es el fichero pedido; así quedan confirmados los dos ficheros. No hay otras lecturas, resultados sin petición ni permisos denegados;
- hay al menos un evento de cuota y **todos** indican `isUsingOverage: false` y `overageStatus: rejected`;
- se ejecutaron 171 pruebas con código 0.

Si fallan las pruebas, `pilot` no llega a ejecutarse y la evidencia es el log de `verify`.

## Activación

1. Con la revisión de Codex sin hallazgos y tu autorización, fusiona la PR. Fusionarla no lanza nada.
2. En la facturación de GitHub, comprueba que queda uso incluido y que no se puede cobrar de más: o no hay método de pago, o hay un presupuesto de Actions con «Stop usage when budget limit is reached».
3. En `claude.ai/settings/usage`, comprueba que queda cuota y que el uso extra está desactivado.
4. En los ajustes del repositorio, comprueba que existe el secreto `CLAUDE_CODE_OAUTH_TOKEN`, sin mostrarlo. Si hace falta renovarlo: `claude setup-token`.
5. En Actions → «Claude phase 2D pilot» → Run workflow, sobre `main`, con los tres valores. No actives el log de depuración.

Si no puedes confirmar el paso 2 o el 3, no lances nada.

## Coste de GitHub Actions

En repositorios privados, los runners estándar consumen el uso incluido del plan. Según la [documentación de facturación](https://docs.github.com/en/billing/concepts/product-billing/github-actions), Linux cuesta 0,006 USD por minuto, así que esta ejecución consume como máximo unos 0,06 USD de ese saldo. Sin método de pago válido, el uso se bloquea al agotarlo; con método de pago, el exceso se cobra salvo que un [presupuesto con corte](https://docs.github.com/en/billing/how-tos/set-up-budgets) lo impida. Un presupuesto recién creado solo cuenta el uso posterior a su creación.

## Permisos

- `verify`: `contents: read` y `actions: read` (para contar ejecuciones anteriores).
- `pilot`: `contents: read`. Sin OIDC, sin app de GitHub, sin escritura. Se usa `base-action`, que no recibe ningún token de GitHub.
- Claude: solo la herramienta `Read`, en modo `dontAsk`, con un directorio de trabajo que contiene esos dos ficheros y [`permissions.blockReadsOutsideWorkingDirectories`](https://code.claude.com/docs/en/settings-reference#permissions-blockreadsoutsideworkingdirectories) activado (CLI 2.1.257 o posterior); `/proc` y los MCP denegados; sin ajustes del proyecto.
- El trabajo de fondo usa también Sonnet (`ANTHROPIC_DEFAULT_HAIKU_MODEL`).
- El secreto solo se pasa al paso de Claude.

La acción está fijada a `bbf0250` (v1.0.298). Instala en el runner Node 18, Bun 1.4.4, sus dependencias y Claude Code 2.1.345. Claude Code se descarga con `claude.ai/install.sh`, que no está fijado por hash.

## Límites

- Una ejecución: cualquier ejecución anterior no omitida, o un reintento, se rechaza.
- Tiempo: 3 + 7 minutos como máximo; el paso de Claude, 4.
- Modelo `claude-sonnet-5-6`, esfuerzo `medium`, sin modelo alternativo.
- `--max-turns 5` y `--max-budget-usd 0.50`. **No son topes estrictos**: en una ejecución anterior de este repositorio la acción informó 17 turnos con un máximo de 8. El workflow marca como fallido un exceso, pero el límite duro es el tiempo.
- No hay reintentos del piloto. La acción reintenta hasta tres veces la instalación de Claude Code.

## Cancelar

Botón «Cancel workflow» de la ejecución, o `POST /repos/{owner}/{repo}/actions/runs/{run_id}/cancel`. La acción entrega la señal al proceso de Claude. Cancelar el runner no demuestra que se haya detenido el consumo en el proveedor: revísalo en `claude.ai/settings/usage`. Si sospechas que el token se expuso, revócalo y genera otro.

## Lo que no está comprobado

- No se ha ejecutado. La combinación de `--tools "Read"`, `dontAsk` y salida estructurada se probará por primera vez en esa ejecución; si falla, la ejecución queda consumida.
- El bloqueo de lectura está documentado, pero no se ha ejercitado en este runner. No es un sandbox: la documentación deja legibles algunos ficheros propios de Claude Code bajo `~/.claude/`, y el proceso de la CLI puede leer más que sus herramientas. Una lectura fuera de alcance que se intente queda detectada en la traza, después.
- Si la CLI omite un campo que se exige, la ejecución falla aunque Claude haya respondido bien, y queda consumida.
- Que el secreto exista y sea válido hoy. La última ejecución correcta con OAuth fue el 22-12-2026; no prueba la disponibilidad actual.
- El uso extra no se puede bloquear desde el workflow: solo se detecta después (`extra_usage`).
- El token está en el entorno del proceso de Claude. Las restricciones anteriores lo reducen, pero no son un sandbox.
- Repetir el piloto exige borrar la ejecución anterior o cambiar el workflow, siempre con una decisión explícita.
