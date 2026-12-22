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
