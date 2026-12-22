# Orquestador — Fase 1 (simulación)

Decide qué agente/modelo **se usaría** para un encargo. No lanza nada, no usa red ni credenciales. Python 3.11, solo librería estándar.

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

- **Límites**: como máximo 50 turnos y 14.400 segundos. Quien llama puede bajarlos con `Limits`, nunca subirlos; la tarea no puede cambiarlos. Cero y negativos se rechazan.
- **Roles**: Claude Code ejecuta siempre el desarrollo y Codex revisa. Si Claude Code no está disponible, se bloquea. `fallback_policy` solo admite `block` o `escalate-to-dot`; ninguna sustituye de agente.
- **Modelo preferido**: opcional e informativo; debe pertenecer al agente asignado (`claude-*` en desarrollo, `gpt-*` o `codex-*` en revisión). No se comprueba que exista.
- **Costes**: estimado y real por proveedor (`anthropic`, `openai`), en céntimos. `null` = desconocido. Cualquier importe mayor que 0 se rechaza.
- **Artefactos**: `artifact_references` son textos opacos; no se abren, resuelven ni verifican.

`router.py` y `catalog.json` (Fase 1) todavía listan a Codex como preferencia secundaria de desarrollo. Hoy su ruta de desarrollo es `partial` y no se selecciona, pero la garantía de no sustitución solo la impone el compilador. Un despachador debe exigir un `compile_prompt` correcto y el agente `spec.executor`.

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
6. Aplicar `max_turns` y `timeout_seconds` desde fuera del agente.
