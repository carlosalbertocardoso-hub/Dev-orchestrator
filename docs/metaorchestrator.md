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

- **Estado** (run 51272799022, 2026-12-23): el notebook del run 51050905159 terminó `COMPLETE` en 2 Tesla T4. No crear otro para repetir el piloto.
- **Cuotas en esa lectura**: GPU 7,37 h usadas y 22,63 libres de 30; TPU 0 de 20; renuevan el 2026-12-26. Inferencia de Benchmarks: 0 de 10 USD diarios y 0 de 100 USD mensuales incluidos.
- **Para volver a leer**: Actions → *Kaggle connection diagnostic* → *Run workflow*. Solo lee.
- **Benchmarks**: la CLI permite `benchmarks tasks push/run/list/download` ([documentación](https://github.com/Kaggle/kaggle-cli/blob/main/docs/benchmarks.md)), pero no se ha ejecutado ninguna tarea: capacidad `pending`. Uso previsto: comparar plantillas de prompt y modelos con casos sintéticos y métricas deterministas.
- Tareas compatibles, CPU por defecto: análisis de datasets públicos, embeddings/RAG sobre datos autorizados, evaluación y ajuste de modelos abiertos, series temporales. Nunca hosting, endpoints, CI genérica ni evasión de cuotas.
- `www.kaggle.com` no era accesible al preparar esta fase: condiciones y cuotas publicadas en la web quedan sin verificar.

## Oportunidades priorizadas

Coste incremental cero en las tres; impacto y esfuerzo son estimaciones, sin medir.

| # | Oportunidad | Evidencia | Impacto | Esfuerzo | Condición |
|---|---|---|---|---|---|
| 1 | Despachar `ibf-lead-lines-1`: cierra la falsificación de líneas en el aviso de leads de iBufetes | puerta simulada y preimagen vigentes el 2026-12-23 | medio | muy bajo | aprobar el digest |
| 2 | Revisor de cumplimiento de textos publicitarios para iBufetes e iClínicas ([benchmarks.md](benchmarks.md)) | reglas escritas en el `AGENTS.md` de iBufetes | alto | medio | decidir sobre los términos de Kaggle |
| 3 | Llevar a iBufetes el filtro de enlaces y señuelos de iClínicas (`src/lib/leads/antispam.ts`) | iBufetes tiene campo trampa y tiempo mínimo, no filtro de enlaces; su confirmación es un texto fijo, así que solo reduce el phishing que llega al buzón interno | bajo | bajo | preparar el encargo tras el 1 |

Sin priorizar: Proximiti y Condoti (este sin repositorio registrado). El `tsc` de iClínicas no se puede corregir por el dispatcher, porque ninguna prueba nueva fallaría en la base.
