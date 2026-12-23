# Piloto 2E: una entrega acotada iniciada por un comentario

Estado: **preparado, no ejecutado ni armado**. Workflow: `.github/workflows/claude-phase-2e-pilot.yml`; lógica: `.github/pilot/phase_2e.py`. El puente general sigue deshabilitado.

## Comando

Un comentario en la issue 15, escrito exactamente así, sin nada más:

```
/pilot phase-2e-v1
```

Solo cuenta si la issue está abierta, lo publica el propietario (identificador numérico `266440676`) y la variable de repositorio `PHASE_2E_ARMED` vale `phase-2e-v1`. Sin la variable, el comentario no hace nada y no consume el intento.

Hay **un único intento**. La puerta exige además que su propio run lleve esa marca; si no, rechaza. Cualquier run con título `phase-2e attempt` bloquea los siguientes, haya terminado bien o mal. Una variante con mayúsculas o espacios también puede marcarse como intento y ser rechazada después: copia el comando literal.

## Qué hace

| Trabajo | Secreto | Función |
| --- | --- | --- |
| `gate` (2 min) | no | Valida el evento y que no exista un intento anterior |
| `propose` (5 min) | OAuth | Claude lee `orchestrator/model_policy.py` y `tests/orchestrator/test_model_policy.py` de `0d85418` y devuelve **casos como datos** |
| `verify` (3 min) | no | Valida los casos, genera el método con código fijo, comprueba el diff y ejecuta la suite: 172 pruebas |

Claude no escribe código: elige entre 1 y 6 combinaciones de rasgos críticos, riesgo y `xhigh`. La configuración de Claude y los controles de evidencia son los del piloto 2D. El máximo total sigue en 10 minutos.

## Controles

- El cuerpo del comentario nunca se interpola en scripts ni llega al prompt. No elige modelo, permisos ni alcance.
- `GITHUB_TOKEN` es de solo lectura en todos los trabajos; ninguna credencial queda en los checkouts.
- El secreto solo llega al paso de Claude, que ve un directorio con dos ficheros verificados.
- La evidencia de `propose` es la del [piloto 2D](phase-2d-pilot.md), salvo que las pruebas se ejecutan después. Exige además una propuesta válida (`proposal_invalid`, con el motivo en `proposal_refused`).
- `--max-turns 5` es un objetivo, no un tope estricto. El límite duro es el tiempo.

## Antes de armar (propietario)

1. Incorporar la PR tras la revisión independiente. Incorporarla autoriza este encargo fijo, pero no lo lanza.
2. Comprobar que GitHub no puede cobrar de más (sin método de pago, o presupuesto de Actions con «Stop usage»).
3. Comprobar en `claude.ai/settings/usage` que hay cuota y el uso extra está desactivado.
4. Comprobar que existe el secreto `CLAUDE_CODE_OAUTH_TOKEN`, sin mostrarlo.
5. Crear la variable `PHASE_2E_ARMED` = `phase-2e-v1` (Settings → Secrets and variables → Actions → Variables). Borrarla después del intento.

Ante cualquier duda, no armar.

## Detectar el run desde el conector

1. Publicar el comando y guardar el `id` del comentario que devuelve GitHub.
2. Listar `GET /repos/{owner}/{repo}/actions/workflows/claude-phase-2e-pilot.yml/runs` y buscar el título `phase-2e attempt (comment <id>)`.
3. Leer los logs de los trabajos: `PILOT_EVENT` (gate), `PILOT_EVIDENCE` (propose), `PILOT_VERIFICATION` y `PILOT_PATCH` (verify). No se suben artefactos.

Si no aparece ningún run, o el conector no puede leerlo, parar. No lanzar nada a mano para simular el éxito.

## Publicar el resultado (coordinador)

Solo si el run entero termina en `success`, `PILOT_EVIDENCE` y `PILOT_VERIFICATION` dicen `passed` y `comment_id` coincide con el recibo:

1. Crear una rama nueva desde `0d85418e12af04f0fa6aa6ff3de685352901c3aa`.
2. Aplicar `PILOT_PATCH` (una cadena JSON con un diff unificado) a `tests/orchestrator/test_model_policy.py` y comprobar que el blob resultante es `result_blob`.
3. Abrir una PR draft contra `claude/dreamy-lovelace-u959el` (#12), sin fusionar.
4. Pedir la revisión con el comentario `@codex review`, indicando el SHA exacto del commit.

El workflow no publica nada: no tiene permiso de escritura.

## Procedencia Dot

Un comentario del propietario, venga de la web o de ChatGPT, **no demuestra que lo haya iniciado Dot**. `via_app` solo registra la app que lo publicó, si la hubo. Falta un único paso para acreditarlo: que Dot envíe el comentario y conserve su propio recibo (hora, `id` del comentario y run asociado).

## Limitaciones

- No se ha ejecutado ningún evento real: no está comprobado que un comentario del conector dispare este workflow ni que la variable y el filtro se evalúen como se espera.
- El control de intento único depende del historial de runs. Si alguien borra el run, o GitHub lo elimina por retención, deja de recordarlo; borrar la variable tras el intento lo cubre.
- Si el intento falla, repetirlo requiere una versión nueva del comando y otra revisión. No hay reintentos ni reparación automática.
- El margen de decisión de Claude es pequeño a propósito: el test podría generarse sin modelo. El piloto demuestra el recorrido, no capacidad de desarrollo general.
