# Inventario de skills, plugins y herramientas (2026-12-25)

Fuente de verdad: `orchestrator/toolbox.json` (skills) y `orchestrator/capabilities.json` (servicios). Decisiones: `adopt` usar; `on_demand` cargar solo si la tarea lo pide; `adapt` tomar el método; `evaluate` no usar sin auditar y comparar; `discard` no usar.

Revisión **estática**: repositorios, documentación y archivos presentes en la sesión. No se ejecutó ningún script, hook ni MCP de terceros, ni se hizo comparación con/sin skill; ninguna decisión afirma ahorro o calidad medidos.

Lo que se copia de terceros vive en [metodos/](metodos/), con autor, versión y licencia: [depurar un fallo](metodos/depurar.md) y [revisar una web](metodos/revisar-web.md). El ejecutor nunca lo recibe.

| Id | Categoría | Decisión | Versión · licencia | Código | Motivo |
|---|---|---|---|---|---|
| `prompt-contract` | prompt | adopt | repo · propio | no | Contrato verificable sin coste de modelo |
| `claude-api` | prompt | on_demand | Claude Code 2.1.357 · con Claude Code | no | Solo al construir sobre la API de Claude |
| `planner` | planning | adopt | repo · propio | no | Reparto determinista; evita una segunda planificación por LLM |
| `superpowers` | planning | discard | 7.1.0 · MIT | sí | Plugin completo con hook de arranque; duplica planificación y revisión |
| `systematic-debugging` | debugging | discard | 7.1.0 · MIT | no | Se prefiere debugging-method, más centrado en reproducir antes de suponer |
| `debugging-method` | debugging | adopt | mattpocock/skills 688f28b · MIT | no | Método corto copiado y adaptado; nada que instalar |
| `claude-debug` | debugging | on_demand | Claude Code 2.1.357 · con Claude Code | no | Nativa, sin instalar nada |
| `code-review` | qa | adopt | Claude Code 2.1.357 · con Claude Code | no | Revisión previa local; Codex sigue siendo la revisión independiente |
| `codex-review` | qa | adopt | servicio · suscripción | no | Revisor independiente del autor |
| `pr-review-toolkit` | qa | discard | c9308d8 (repo) · por plugin | sin auditar | Duplica code-review y Codex |
| `webapp-testing` | qa | on_demand | 719bc4d (repo) · Apache-2.0 (según repo) | sí | Pruebas de interfaz con Playwright; incluye scripts |
| `security-review` | security | adopt | Claude Code 2.1.357 · con Claude Code | no | Nativa, para cambios sensibles hechos en sesión |
| `agentic-actions-auditor` | security | evaluate | c8b8821 · CC BY-SA 4.0 | no | Útil al cambiar workflows con IA; no se copia porque obliga a compartir igual |
| `codex-security` | security | evaluate | 0.16.0 (7c21213) · no vista | sin auditar | Sin licencia visible ni auditoría |
| `frontend-design` | frontend | adopt | SKILL.md sha256 42404e3879f2 · Apache-2.0 | no | Solo instrucciones |
| `web-checklist` | frontend | adopt | vercel-labs/web-interface-guidelines 434b7f9 + impeccable acb4cfe · MIT y Apache-2.0 | no | Lista corta copiada y adaptada; nada que instalar |
| `impeccable` | frontend | discard | 4.9.1 (acb4cfe) · Apache-2.0 | sí | Descarga un binario, actúa tras cada edición y pregunta mucho; se copia solo su lista |
| `xlsx` | data | on_demand | 719bc4d (repo) · Apache-2.0 | sí | Hojas de cálculo; ejecuta scripts |
| `data-plugin` | data | on_demand | sincronizado · no vista | sin auditar | Ya instalado en la cuenta; cargar solo la skill concreta |
| `deep-research` | research | on_demand | sincronizado · no vista | no | Cara en turnos: solo si una búsqueda dirigida no basta |
| `algorithmic-art` | media | on_demand | 719bc4d (repo) · Apache-2.0 | sí | Generación visual local, sin servicio de pago |
| `ffmpeg` | media | on_demand | 6.1.1 (Ubuntu) · LGPL/GPL según compilación | sí | Vídeo y audio en local, sin cuota |
| `pillow` | media | on_demand | 13.0.0 · MIT-CMU | sí | Imagen en local, sin cuota |
| `codex-imagegen` | media | evaluate | 0.180.0 (cc8ab2e) · no vista | sin auditar | Consume cuota o saldo no verificado |
| `codex-skill-creator` | prompt | on_demand | 0.180.0 (cc8ab2e) · no vista | sin auditar | Solo para crear skills |
| `skill-creator` | prompt | adapt | 719bc4d (repo) · Apache-2.0 | sí | Se adopta el método con/sin skill, no su ejecución automática |
| `openai-skills` | prompt | discard | 49f948f · por skill | sí | Repositorio deprecado |
| `security-guidance` | security | evaluate | c9308d8 (repo) · Apache-2.0 (repo) | sin auditar | Posibles hooks sin auditar |
| `rtk` | context | discard | a73d9bb · Apache-2.0 y BUSL-1.1 | sí | El dispatcher no usa Bash; el hook reescribe comandos |
| `native-context` | context | adopt | Claude Code 2.1.357 · con Claude Code | no | Skills bajo demanda, disable-model-invocation y compactación |

## Evidencia de comunidad

| Fuente | A favor | En contra |
|---|---|---|
| [superpowers #1953](https://github.com/obra/superpowers/issues/1953) (2026-07, cerrada) | un comentario: decide mejor antes de implementar | otro: ~900k tokens frente a ~127k sin él, resultado similar (anécdota) |
| [superpowers #1600](https://github.com/obra/superpowers/issues/1600) (2026-05, cerrada) | resuelta | ~3.315 tokens de arranque |
| [superpowers #1152](https://github.com/obra/superpowers/issues/1152) (abierta) | mantenedor con cambios en versiones posteriores | consumo de la cuota de 5 h en Codex |
| [superpowers #1194](https://github.com/obra/superpowers/issues/1194) (2026-04, cerrada) | doble revisión sustituida en v6 | 68M frente a 3,3M tokens en un caso |
| [rtk #5005](https://github.com/rtk-ai/rtk/issues/5005) (abierta) | — | las reglas de permisos no casan con el comando reescrito |
| [rtk #1035](https://github.com/rtk-ai/rtk/issues/1035) (abierta) | — | se pierde salida de CI |

Reddit: los hilos indicados en la issue **no son accesibles** desde la sesión; no se han usado como evidencia.

## Conexiones por superficie

| Superficie | Acreditado | Descubierto sin comprobar | Caducado o ausente |
|---|---|---|---|
| ChatGPT (comentarios de la issue #29) | GitHub, Supabase (lectura) | Google, correo, SEO, multimedia, navegador | Hugging Face no expuesto |
| Sesión Claude Code cloud | GitHub | Gmail, Drive, TinyFish conectados, sin uso aquí | Hugging Face, Supabase, Canva, Gamma (`needs_reconnect`) |
| GitHub Actions | Claude (OAuth), Kaggle (estado, cuota, GPU) | — | sin MCP ni skills por diseño |
| Codex | revisión de PR | skills incluidas: `create-statusline`, `imagegen`, `match-settings-to-the-task`, `openai-docs`, `review-agent`, `skill-creator`, `skill-installer` (nombres vistos en `openai/codex`; contenido y licencia no auditados) | documentación de skills de Codex no accesible desde la sesión |

Actualización del mandato 23/12: PR #38 registra Vercel y GSC en lectura, GA4 bloqueado; conciliar estado en CHECKPOINT DVS. No implica escritura ni deploy. Las credenciales históricas de Actions no se consideran disponibles; D1 está en uso desde el 24/12. Superpowers permanece descartado para el dispatcher; ninguna instalación nueva autorizada. Las skills de negocio se seleccionan por tarea y superficie, sin gasto ni instalación adicional.
