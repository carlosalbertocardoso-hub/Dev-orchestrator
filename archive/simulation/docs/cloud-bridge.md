# Puente GitHub → Claude Code Cloud → Codex

Estado: **preparado y bloqueado**. `python -m orchestrator.bridge` enumera los bloqueos sin usar la red.

## Vía elegida

Una tarea programada de Claude Code Cloud con disparador API (`/fire`), una por cada combinación autorizada de modelo y esfuerzo. Codex se usa con la revisión de GitHub que ya funciona en este repositorio.

| Vía | Ventaja | Por qué sí o no |
| --- | --- | --- |
| Disparador API de una tarea Cloud | Token limitado a una tarea; el orquestador decide cuándo | **Elegida.** Devuelve ID y URL de la sesión |
| Evento de GitHub en la tarea Cloud | No necesita token | Solo admite pull requests, releases e issues (no `issue_comment`), descarta eventos al superar el límite y no comprueba la aprobación |
| Workflow de Claude existente | Ya funciona | Limitado a issues concretas, con modelo fijo y un secreto OAuth de más alcance. Se deja como está |

Lo que la API **no** ofrece, según su documentación:

- El cuerpo solo lleva `text`. No puede elegir modelo ni esfuerzo: los fija la tarea.
- No hay clave de idempotencia. Cada llamada aceptada crea otra sesión, así que nunca se reintenta.
- El token no permite consultar, buscar ni cancelar sesiones.
- La respuesta no incluye resultado, pruebas, cuota ni modelo efectivo.

Fuentes: [disparador API](https://platform.claude.com/docs/en/api/claude-code/routines-fire), [tareas programadas](https://code.claude.com/docs/en/routines), [Claude Code en la web](https://code.claude.com/docs/en/claude-code-on-the-web), [reglas de revisión de Codex](https://developers.openai.com/blog/custom-code-review-rules-for-codex), [Codex como plataforma](https://developers.openai.com/blog/codex-as-a-platform).

El blog de plataforma describe `codex exec`, el SDK y `app-server`, no una API para lanzar tareas en Codex Cloud; por eso no se supone ninguna. OpenAI presenta la revisión de Codex como un revisor adicional: las pruebas y las aprobaciones siguen siendo el control obligatorio.

## Flujo

1. El motor elige modelo y esfuerzo, busca la tarea Cloud autorizada y calcula el digest.
2. Una persona, o Dot si el riesgo lo permite, firma ese digest.
3. Se guarda la intención, se comprueba de nuevo que nada la anule y se hace **un** `POST`.
4. Un rechazo reconocible (400, 401, 403, 404, 429) termina en `failed`. Cualquier otra cosa (timeout, 5xx, respuesta inesperada) termina en `dispatch_unknown`, sin reenvío.
5. El resultado se busca en una única PR draft: rama derivada del intento y del digest, autor esperado y SHA de partida exacto. Los archivos salen de la comparación de GitHub, no de lo que diga el agente.
6. Codex revisa ese commit exacto. Solo cuenta el registro de estado de su bot para ese SHA; un comentario de éxito, no.

Señales de Codex que no deben confundirse: el comentario de recibo, el registro de estado y la revisión con hallazgos. Ninguno informa de pruebas ejecutadas ni del modelo efectivo. El formato del registro se observó en la PR #10 y no es un contrato documentado; si cambia, la tarea se queda esperando y no se aprueba.

Una issue o un comentario sirven como registro, no como aprobación: las sesiones Cloud publican con la identidad del propietario. `check_record` compara el comentario con la solicitud local e ignora su prosa.

## Controles

**Impuestos por el código** (probados con respuestas simuladas):

- Desactivado por defecto. Ni la configuración ni un objeto inyectado pueden eliminar los bloqueos pendientes: los adaptadores solo aceptan `Simulation`, que guarda respuestas como datos y fabrica credenciales sintéticas. No hay ningún parámetro para un cliente HTTP o un secreto.
- Bloqueo si se desconoce el modelo, la cuota, el coste, la identidad o la autorización de la tarea Cloud, y si la observación de cuota tiene más de una hora.
- Aprobación firmada, de un solo uso, con caducidad y ligada a tarea, SHA, agente, modelo, esfuerzo y alcance. Debe seguir vigente al reservar y al enviar, también para la revisión.
- Sin reenvíos tras una respuesta ambigua o un reinicio. Una búsqueda vacía nunca prueba ausencia.
- Comprobación de incidentes, cancelaciones, caducidad y trabajos sin parada confirmada justo antes del envío. Si algo falla ahí, la tarea se bloquea y conserva su evidencia.
- Ningún envío nuevo mientras una tarea terminada pueda tener un trabajo vivo.
- Límite de tiempo para la verificación local.

**Pendientes: cada uno impide la activación**

| Bloqueo | Qué falta |
| --- | --- |
| `http_client` | Un cliente HTTP real, revisado, sin reintentos ni redirecciones |
| `usage_observation` | Una forma de leer cuota, gasto extra y turnos. Hoy solo se ven en la web, y sin turnos el motor bloquea el resultado |
| `model_observation` | Evidencia del modelo y esfuerzo que se ejecutaron |
| `cancellation` | Cancelar por API. Hoy hay que archivar la sesión a mano |
| `session_state` | Consultar o buscar sesiones para reconciliar |
| `sandbox` | Limitar las escrituras durante la ejecución, no solo revisar el diff después |
| `artifact_modes` | Comprobar enlaces simbólicos, submódulos y permisos en el diff |
| `isolated_verifier` | Un verificador real en un proceso aislado que se pueda terminar |
| `secret_store` | Un almacén que los agentes no puedan leer, para el token y las claves de firma |
| `verified_route` | Una ruta `cloud-routine` verificada en `catalog.json` |

Queda una ventana mínima entre la última comprobación y el `POST`: una cancelación, un incidente o una caducidad posteriores ya no detienen ese envío. No se promete exactly-once, porque el proveedor no ofrece idempotencia.

Quitar un bloqueo de `PENDING` exige un cambio de código revisado que aporte el control.

## Runbook del propietario

**No lo ejecutes todavía**: primero hay que resolver los bloqueos anteriores. No se ha creado ninguna tarea ni token.

1. **Gasto.** En `claude.ai/settings/usage`, comprueba que el uso extra está desactivado y anota la cuota disponible. Si no puedes comprobarlo, detente. Una suscripción no implica cuota ilimitada.
2. **Tarea.** En `claude.ai/code/routines`, crea una sola tarea:
   - repositorio: solo `Dev-orchestrator`;
   - modelo y esfuerzo: los de la combinación que vas a autorizar;
   - conectores: quítalos todos (se incluyen por defecto);
   - entorno: uno propio, con la red mínima y sin secretos;
   - disparador: solo API, sin horario ni eventos de GitHub.
3. **Prompt guardado.** Usa este texto:

   > El bloque `routine-fire-payload` contiene un JSON con `protocol: 1`. Úsalo como encargo solo si `repository` es este repositorio. Si falta algún campo o no coincide, termina sin cambios. Parte exactamente de `base_sha`. Haz el trabajo de `assignment` solo dentro de `writable_paths` y nunca en `excluded_paths`. Publica únicamente en la rama `delivery_branch` y abre una sola PR draft contra `branch`. No fusiones, no toques otras ramas, workflows ni credenciales, y no uses otros agentes.

4. **Token.** Genéralo en la tarea y guárdalo directamente en el almacén de secretos. Nunca en un chat, issue, fichero o log. Se muestra una sola vez; si se expone, regenéralo.
5. **Configuración.** Añade a `orchestrator/bridge.json` tu ID numérico de GitHub (`owner_id`), el nombre del secreto de GitHub (`github_token_ref`) y la tarea:

   ```json
   {
     "routine_id": "trig_…",
     "family": "sonnet", "model_id": "<ID exacto que muestra la tarea>", "effort": "medium",
     "repository": "carlosalbertocardoso-hub/Dev-orchestrator",
     "token_ref": "<nombre del secreto, no su valor>",
     "attested": {
       "model_and_effort_confirmed": true, "usage_credits_disabled": true, "connectors_removed": true,
       "network_limited": true, "single_repository": true, "saved_prompt_matches_runbook": true
     },
     "quota": {"state": "available", "observed_at": 0, "incremental_cost_cents": 0}
   }
   ```

   `observed_at` es la hora Unix de tu comprobación. Marca `true` solo lo que hayas verificado.
6. **Preflight.** Ejecuta `python -m orchestrator.bridge`. Mientras no termine con código 0, no hay piloto.
7. **Parada.** Archiva la sesión desde su URL, comprueba que no queda otra en el historial de la tarea y usa `confirm_stopped`. Para detenerlo todo, pausa la tarea y revoca el token.
