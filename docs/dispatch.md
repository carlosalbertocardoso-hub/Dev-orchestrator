# Despacho de una tarea aprobada

Estado: **preparado, sin lanzar ni armar**. Claude Code desarrolla, Codex revisa, Dot coordina. El puente Cloud sigue deshabilitado.

Piezas: `.github/workflows/orch-dispatch.yml`, `.github/pilot/dispatch.py` (reutiliza `phase_2e.py` sin editarlo) y un manifest por tarea en `.github/pilot/tasks/`.

## Preparar un encargo

Un solo punto de entrada, sin red y sin despachar ni aprobar nada:

```bash
python3 .github/pilot/prepare.py PETICION.json --checkout CLON_LOCAL [--out DIR]
```

La petición (ejemplo: `orchestrator/prepared/ibf-cookie-tests-1.request.json`) la escribe el coordinador: alias de proyecto, TaskSpec (admite omitir campos con valor por defecto), hasta 6 archivos de contexto, 1 o 2 archivos nuevos, aceptación, límites, caducidad (máx. 14 días) y, opcionales, `quota` (`available`, `unknown`, `exhausted`) y `compute`. Sale `0` si queda pendiente de aprobación humana, `2` si queda bloqueado y `1` si la entrada es inválida. `--out` guarda plan y manifest, y no sobrescribe un paquete distinto con el mismo ID. Para despachar, el manifest se incorpora a `.github/pilot/tasks/` y se sigue el circuito de abajo.

- **Proyectos** (`orchestrator/projects.json`): `confirmed` (allowlist del propietario), `runner_access` y `harness`. El despacho solo está disponible con los tres y arnés `python-unittest`. Hoy, solo este repositorio. No se copian tokens entre repositorios.
- **Selección**: `model_policy` dice qué pide la tarea y `catalog.json` qué perfil está acreditado. Solo Sonnet 5.6/medium para desarrollo; `haiku/low` cae a ese perfil. Lo que pida `high` u `opus` se bloquea y escala a Dot. La revisión es de Codex, sin modelo. El modelo efectivo queda `null` hasta que un run lo pruebe.
- **Cuota**: Claude Code no permite consultarla en modo no interactivo; `unknown` se registra y la comprueba quien arma el digest.
- **Kaggle**: perfil de cómputo opcional en `catalog.json`, `unverified`. No bloquea desarrollo. Antes de otra ejecución hay que reconciliar el notebook del run 51050905159 (en `QUEUED` según el diagnóstico 51052508005).

## Primera tarea: `preflight-cli-1`

Ejecutada el 2026-12-23 (run 51255798935, PR #21); no admite otro intento. Comando, en la issue 19 y sin nada más (caduca el 2027-01-06):

```
/dispatch preflight-cli-1 1024397351aa046671426ce0ce99f0e7ca40b6466133042c6deab2329e0ea655
```

El digest es el SHA-256 del manifest: `sha256sum .github/pilot/tasks/preflight-cli-1.json`. Cualquier cambio en él invalida la aprobación.

## Manifest

Fija la TaskSpec completa (repo, SHA base, permisos, archivos, turnos, tiempo, modelo), la caducidad, los archivos de contexto con su SHA-256, los 1 o 2 archivos `.py` nuevos permitidos, sus límites de tamaño y los casos de aceptación. La puerta lo pasa por `validate`, `compile_prompt` y `select`, y bloquea si el perfil autorizado es distinto de Sonnet 5.6/medium. El prompt que recibe Claude es el compilado.

Para otra tarea de bajo riesgo: añadir otro manifest con un `task_id` nuevo, revisarlo e incorporarlo, y armar su digest.

## Fases

1. **Incorporar.** Revisión de Codex y fusión autorizada. No lanza nada.
2. **Aprobar (propietario).** Comprobar que GitHub no puede cobrar de más, que hay cuota en `claude.ai/settings/usage` con uso extra desactivado y que existe el secreto `CLAUDE_CODE_OAUTH_TOKEN` sin mostrarlo. Crear la variable de repositorio `ORCH_ARMED_DIGEST` con el digest. Armar es además tu declaración de que Claude Code está disponible: el compilador la exige y el workflow no puede medirla.
3. **Lanzar (Dot).** Publicar el comando con el conector y guardar su recibo: `id` del comentario, hora y run `orch attempt … (comment <id>)`.
4. **Verificar.** Leer `PILOT_EVENT`, `PILOT_EVIDENCE`, `PILOT_VERIFICATION` y `PILOT_PATCH <estado> <base64>` en los logs del run.
5. **Publicar (coordinador).** Solo con el run en `success` y estado `passed`: decodificar, comprobar `proposal_sha256` y el `blob` de cada archivo, crear una rama desde el SHA base, abrir una PR draft y comprobar que el diff son solo esos archivos.
6. **Revisar.** Pedir `@codex review` del SHA exacto. Sin fusión automática ni reparaciones.

Después del intento, borrar `ORCH_ARMED_DIGEST`.

## Un solo intento

Cada ID y cada digest admiten **un intento**, termine como termine. La puerta distingue `already_attempted` de `already_accepted` (llegó a llamar a Claude) y rechaza si el historial no es claro. Repetir requiere un `task_id` nuevo.

## Aislamiento de la verificación

El código generado nunca se ejecuta en el trabajo que tiene OAuth. En `verify` se ejecuta en un contenedor (imagen `distroless` de Python 3.11 fijada por digest): sin red, código y raíz de solo lectura, usuario sin privilegios, sin capacidades, con límites de memoria, CPU, procesos, tiempo y salida, sin socket de Docker, sin variables del runner y sin `.git`. Antes se sondea; si la sonda falla, el estado es `blocked_no_isolation`, no se ejecuta nada y publicar exige revisión y autorización aparte.

Límites de esa garantía:
- Es un contenedor, no una máquina virtual: comparte el núcleo del runner, que es desechable y no tiene secretos.
- Las pruebas nuevas informan su resultado desde un proceso que ejecuta código generado, así que **pueden falsearlo**. Son más fiables la suite existente (que no importa el módulo nuevo) y los casos de CLI del manifest, juzgados desde fuera. La revisión del diff sigue siendo necesaria.

## Lo que no está comprobado

- Ningún run real de este workflow: ni el prompt compilado en fichero, ni que Claude entregue dos archivos completos en una respuesta.
- `via_app` identifica el conector, **no a Dot**. No se ha comprobado que Dot pueda publicar ese comentario; si no puede, ese es el bloqueo y no se sustituye por otro remitente bajo su nombre.
- El control de intento único depende del historial de runs; borrar la variable tras el intento lo cubre.
