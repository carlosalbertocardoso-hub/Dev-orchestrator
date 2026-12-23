# Metaorquestador (fase 5)

Nada aquí despacha, aprueba, fusiona ni gasta. El circuito de aprobación y ejecución es el de [dispatch.md](dispatch.md).

## Pasos del coordinador

| Paso | Comando | LLM |
|---|---|---|
| Repartir una petición en subtareas | `python3 -m orchestrator.planner PLAN.json` | no |
| Preparar un encargo | `python3 .github/pilot/prepare.py ENCARGO.json --checkout CLON --out DIR` | no |
| Aprobar y despachar | armar el digest y comentar en la issue 19 (humano y Dot) | 1 run |
| Conciliar | `gh run view RUN --log \| python3 -m orchestrator.ledger ingest -` | no |
| Enlazar la PR publicada | `python3 -m orchestrator.ledger link TASK_ID RUN_ID URL` | no |
| Estado y consumo | `python3 -m orchestrator.ledger report` | no |
| Qué capacidades revisar | `python3 -m orchestrator.capabilities --stale-days 30` | no |

El encargo breve (`orchestrator/prepared/brief.example.json`) lleva proyecto, `task_id`, clase (`tests`, `feature` o `maintenance` con `update_files`), objetivo, archivos de contexto y de salida y criterios; en Python, además `module`. `prepare.py` completa SHA base (de `origin/<rama>` del clon: hacer `fetch` antes), rama, exclusiones, turnos, tamaños y caducidad. `baseline_tests` solo se deduce si hay un run registrado sobre ese mismo commit; si no, hay que indicarlo. Se rechaza un `task_id` ya intentado y un archivo ya entregado sobre la misma base. La petición completa sigue valiendo.

El ledger (`orchestrator/ledger.json`) es un archivo versionado: tras `ingest` o `link` hay que confirmarlo. Los logs de Actions caducan.

## Selección de recursos

El planificador decide por tipo de subtarea, clase de datos, complejidad, riesgo, contexto, cuota declarada, coste incremental y capacidad acreditada. No pondera objetivo empresarial, impacto ni tiempo: eso se prioriza a mano. `manual` significa que actúa una persona o Dot. Datos personales solo se quedan en local; a Kaggle y Hugging Face solo van datos públicos o sintéticos.

## Consumo medido (dos runs reales, sin repetirlos)

| Tarea | Turnos | Claude | Entrada / salida | Caché leída / escrita | Coste estimado |
|---|---|---|---|---|---|
| `preflight-cli-1` (módulo y pruebas) | 7 | 54,9 s | 4 / 9875 | 5896 / 14138 | 0,165 USD |
| `ibf-cookie-tests-1` (un archivo de pruebas) | 3 | 10,1 s | 4 / 1688 | 5210 / 5774 | 0,047 USD |

Son tareas distintas: la diferencia no demuestra una optimización. El coste es una estimación del SDK, no un cargo; ambos registran `using_overage=false`. La cuota restante no es observable en modo no interactivo (se consulta con `/usage`).

Palancas disponibles en sesiones interactivas según la [documentación de costes](https://code.claude.com/docs/en/costs), no medidas aquí: `/model`, `/effort`, `/compact`, `/clear`, skills bajo demanda, herramientas MCP diferidas, subagentes solo para aislar salidas voluminosas. El dispatcher ya limita turnos, herramientas (`Read`), MCP y contexto.

## Kaggle

- **Último estado conocido** (run 51052508005, 2026-12-22): notebook del run 51050905159 en `QUEUED`; autenticación y cuota legibles. No se conoce el estado actual. Ninguna GPU acreditada. No crear otro notebook.
- **Para conciliar** (propietario o Dot): Actions → *Kaggle connection diagnostic* → *Run workflow*. Solo lee: estado, métricas si terminó, cuota de aceleradores (`kaggle quota`) y, por separado, cuota de inferencia (`kaggle benchmarks quota`, USD por periodo). Ya no se lanza al fusionar.
- **Benchmarks**: la CLI permite `benchmarks tasks push/run/list/download` ([documentación](https://github.com/Kaggle/kaggle-cli/blob/main/docs/benchmarks.md)), pero no se ha ejecutado en esta cuenta: capacidad `pending`. Uso previsto, tras leer la cuota: comparar plantillas de prompt y modelos con casos sintéticos y métricas deterministas.
- Tareas compatibles, CPU por defecto: análisis de datasets públicos, embeddings/RAG sobre datos autorizados, evaluación y ajuste de modelos abiertos, series temporales. Nunca hosting, endpoints, CI genérica ni evasión de cuotas.
- `www.kaggle.com` no era accesible al preparar esta fase: condiciones y cuotas publicadas en la web quedan sin verificar.

## Oportunidades priorizadas

Son hipótesis: impacto y esfuerzo no están medidos y los repositorios de negocio no se han revisado en esta fase.

| # | Oportunidad | Impacto | Esfuerzo | Condición |
|---|---|---|---|---|
| 1 | Publicar la PR de `ibf-cookie-tests-1` (ya pagada y verificada) | medio | muy bajo | ninguna; sin LLM |
| 2 | Primer mantenimiento real: `ibf-lead-lines-1` ([dispatch.md](dispatch.md)) | medio | muy bajo | fusión y aprobación del digest |
| 3 | iClínicas: corregir el `tsc` que falla en la base y recuperar la comprobación de tipos | medio | bajo | una prueba nueva debe fallar en la base |
| 4 | Componente común de consentimiento y analítica para iClínicas e iAbogadosMarketing, sin compartir datos | medio | medio | confirmar duplicidad |
| 5 | Proximiti: pruebas de canje de promociones y QR antes de crecer | alto | bajo | elegir módulo |
| 6 | Registrar Condoti (sin repositorio en `projects.json`) | por valorar | bajo | indicar repositorio |
| 7 | Evaluar prompts con Kaggle Benchmarks | bajo | medio | cuota verificada |
