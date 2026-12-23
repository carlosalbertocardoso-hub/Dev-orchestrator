# Matriz de cierre v1 (issue #29)

Estados: **Operativo** = probado en ejecución real. **Verificado** = probado en CI o contenedor, sin uso real aún. **Bloqueado** = depende de algo externo o del propietario. **No implementado** = no existe.

## Requisitos

| Requisito (origen) | Estado | Evidencia y validación | Límite o pendiente |
|---|---|---|---|
| Delegar en Claude Code y en Codex (#1, #2) | Operativo | PR #4 y #5; runs de despacho | Codex no se lanza solo |
| Claude desarrolla desde un comentario de ChatGPT (#13, #15, #19) | Operativo | [51255798935](https://github.com/carlosalbertocardoso-hub/Dev-orchestrator/actions/runs/51255798935), [51267912847](https://github.com/carlosalbertocardoso-hub/Dev-orchestrator/actions/runs/51267912847) | exige armar el digest |
| Varios proyectos con token de solo lectura (#22) | Operativo | run 51267912847 | congelado para v1 |
| Revisión independiente de Codex (#3, #7) | Operativo | PR #25, #28, #30 | se pide por comentario |
| Modificar archivos existentes (#26) | Operativo | [51280408572](https://github.com/carlosalbertocardoso-hub/Dev-orchestrator/actions/runs/51280408572): 191 pruebas previas y 4 nuevas, PR #31 revisada por Codex y fusionada | hasta 2 archivos |
| Selección de agente, modelo, esfuerzo y skills (#3, #11) | Operativo con un perfil; skills verificadas | runs con modelo servido igual al pedido; `tests/orchestrator/test_toolbox.py` | Haiku, Opus y `high` sin acreditar: bloquean. La selección no cambia el esfuerzo del dispatcher (`medium`) |
| Escalada automática tras fallo (#3) | Verificado solo en simulación | `tests/orchestrator/` | la ruta real no escala: `repair` + nueva aprobación |
| TaskSpec, compilador y crítica del prompt (#7, #8) | Verificado | pruebas; `prepare.py` | crítica determinista; la semántica es la revisión de Codex del manifest, no un crítico LLM aparte |
| Bucles acotados y recuperación (#7, #9) | Verificado | un intento por digest, `repair` máx. 2 | sin bucle automático dentro del run |
| Motor con estados, SQLite y puente Cloud (#9, #11) | Verificado, inactivo | pruebas con adaptadores falsos | la ruta real usa runs de GitHub y el ledger; `/fire` no tiene idempotencia |
| Conciliación duradera y sin duplicados (#24) | Operativo | `status` reconstruyó desde GitHub los dos runs históricos | los logs caducan |
| Publicación de lo verificado (#24, #26) | Operativo en local; `--publish` verificado sin uso real | `materialize` reprodujo la PR #21; prueba de `publish` con GitHub simulado | armar, despachar y fusionar siguen siendo humanos |
| Punto de entrada único (#22, #29) | Operativo | `coordinator.py` | Dot no puede ejecutarlo: lo hace una sesión |
| Seguridad y aislamiento (#7, #19) | Operativo | contenedor sin red; 2 workflows con permisos de escritura retirados; CI sin secretos | `main` sin protección de rama comprobada |
| Control de calidad (#7) | Operativo | CI en cada PR (PR #30: ambas suites en verde, con Docker) | — |
| Ahorro de tokens, contexto y cuotas (#3, #24) | Límites operativos; edición parcial verificada sin run real | 3 runs: 19.761 tokens de salida, 0,35 USD estimados. Offline sobre PR #31: 971 frente a 15.859 bytes para `store.py` | ahorro de tokens sin medir; cuota restante de Claude no observable |
| Revisión periódica de capacidades (#3) | Verificado el informe | paso semanal en `tests.yml` | el disparo programado se verá tras fusionar; no investiga novedades solo |
| Inventario y evaluación de skills, plugins, MCP y OSS (#3, #29) | Verificado por revisión estática | [inventory.md](inventory.md), `toolbox.json` | sin ejecución ni comparación con/sin skill; Reddit inaccesible; skills de Codex solo por nombre |
| Alternativas libres y multimedia (#3) | Catalogadas, sin uso real | `ffmpeg`, `pillow`, skills locales | generación con modelos (imagen, vídeo, voz) sin cuota verificada |
| Kaggle: estado, cuotas, catálogo, GPU (#22, #24) | Operativo | runs [51272799022](https://github.com/carlosalbertocardoso-hub/Dev-orchestrator/actions/runs/51272799022), 51274266213 | solo el benchmark piloto usó GPU; TPU sin probar |
| Kaggle Benchmarks y Model Proxy (#29) | Bloqueado | [51277751033](https://github.com/carlosalbertocardoso-hub/Dev-orchestrator/actions/runs/51277751033): la subida exige verificar teléfono e identidad | tarea y workflow listos; precios, tope de salida y condiciones sin comprobar |
| Hugging Face y Supabase (#29) | Supabase acreditado desde ChatGPT; Hugging Face bloqueado | comentario en la issue #29 | en Claude ambos en `needs_reconnect`; opcional |
| Vercel y Google Cloud | No disponible | sin conector ni credencial | opcional |
| Traspaso nativo Dot → Codex Cloud / Claude Cloud con retorno | Bloqueado | OpenAI documenta iniciar trabajo desde un Dot, sin API ni parámetros de repo o PR; las tareas cloud de Claude requieren token y no son idempotentes | ruta real: `/dispatch`, o sesión iniciada por el propietario |

## Lo que requiere al propietario

Para aceptar el cierre:

1. Revisar y fusionar la PR consolidada.
2. Aceptar o resolver las limitaciones: Kaggle Benchmarks; formato de edición parcial y `--publish` sin uso real (se ejercitarán en el próximo encargo de mantenimiento, sin piloto aparte); perfiles distintos de Sonnet `medium`; traspaso automático desde Dot; evaluación de skills solo estática.

Opcional:

- Verificar teléfono e identidad en [Kaggle](https://www.kaggle.com/settings).
- Reconectar Hugging Face y Supabase en [claude.ai → Conectores](https://claude.ai/customize/connectors).
- Borrar la variable `PHASE_2E_ARMED` si aún existe.
