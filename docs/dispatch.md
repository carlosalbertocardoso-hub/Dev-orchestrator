# Despacho de una tarea aprobada

Estado: **tres despachos históricos acreditados; suspendido para nuevas ejecuciones**. El propietario ha ordenado separar secretos y workflow en un ejecutor privilegiado (D1): primera prueba sintética superada, ver [d1-ejecutor.md](d1-ejecutor.md). No restaurar secretos aquí. No armar, despachar ni aplicar la configuración histórica siguiente sin autorización específica. [AGENTS.md](../AGENTS.md) y CHECKPOINT DVS delimitan el mandato vigente. El puente Cloud sigue inactivo; prueba nativa aplazada.

Piezas: `.github/workflows/orch-dispatch.yml`, `.github/pilot/dispatch.py` (reutiliza `phase_2e.py` sin editarlo) y un manifest por tarea en `.github/pilot/tasks/`.

## Preparar un encargo

Un solo punto de entrada, sin red y sin despachar ni aprobar nada:

```bash
python3 .github/pilot/prepare.py PETICION.json --checkout CLON_LOCAL [--out DIR]
```

El coordinador puede escribir un encargo breve en lugar de la petición completa, y conciliar el run después sin consumir tokens: ver [manual.md](manual.md). La petición completa (ejemplo: `orchestrator/prepared/ibf-cookie-tests-1.request.json`) la escribe el coordinador: alias de proyecto, TaskSpec (admite omitir campos con valor por defecto), hasta 6 archivos de contexto, 1 o 2 archivos nuevos, aceptación, límites, caducidad (máx. 14 días) y, opcionales, `base_branch` (obligatorio en Proximiti), `quota` (`available`, `unknown`, `exhausted`) y `compute`. Sale `0` si queda pendiente de aprobación humana, `2` si queda bloqueado y `1` si la entrada es inválida. `--out` guarda plan y manifest, y no sobrescribe un paquete distinto con el mismo ID. Para despachar, el manifest se incorpora a `.github/pilot/tasks/` y se sigue el circuito de abajo.

- **Proyectos** (`orchestrator/projects.json`): repositorio confirmado, rama predeterminada, `access` y `harness`. La puerta solo acepta repositorios confirmados y con el arnés de su proyecto.
- **Selección**: `model_policy` dice qué pide la tarea y `catalog.json` qué perfil está acreditado. Sonnet 5.6/medium para desarrollo; `haiku/low` cae a ese perfil. Un encargo difícil (`complexity: high`) o una corrección (`-rN`) piden Opus 5.6/high, aún sin acreditar; el ejecutor pasa el modelo del encargo ya comprobado. Lo delicado (riesgo alto, seguridad, permisos, arquitectura) no entra solo en la cola. La revisión es de Codex, sin modelo. El modelo efectivo queda `null` hasta que un run lo pruebe.
- **Cuota**: Claude Code no permite consultarla en modo no interactivo; `unknown` se registra y la comprueba quien arma el digest.
- **Kaggle**: perfil de cómputo opcional en `catalog.json`, `unverified`. No bloquea desarrollo. Antes de otra ejecución hay que reconciliar el notebook del run 51050905159 (en `QUEUED` según el diagnóstico 51052508005).

## Verificador Node/TypeScript

`harness: node-test`, en `.github/pilot/node_verify.py`. Instala con `npm ci --ignore-scripts` desde el `package-lock.json` de la SHA base (solo registro público de npm; aquí hay red, pero no código del repositorio ni secretos). Después, en el mismo contenedor sin red que Python (imagen Node 24 fijada por digest), ejecuta `npm test` en la base y con los archivos nuevos, cada prueba nueva aislada y sin sus `subjects`, y `tsc --noEmit`.

Aceptación: `{"harness": "node-test", "subjects": [...], "criteria": [...]}`; límites: `max_file_bytes`, `max_total_bytes`, `baseline_tests`, `min_new_tests`.

Límites: solo scripts `node --test …` o `tsx --test …`; no ejecuta lint, build, e2e ni `test:db`; si `tsc` ya falla en la base (hoy, `agencia-clinicas`), los tipos no se exigen. Como en Python, las pruebas nuevas informan su propio resultado y la revisión del diff sigue siendo necesaria.

## Acceso a los repositorios de negocio (referencia histórica, no configurar ahora)

El `GITHUB_TOKEN` del workflow solo alcanza a este repositorio. Para los demás se usa una GitHub App propia, gratuita, con tokens de una hora, limitados a un repositorio y de solo lectura:

1. GitHub → Settings → Developer settings → GitHub Apps → **New GitHub App**. Nombre libre; Homepage URL: la de este repositorio; **Webhook → Active: desmarcado**.
2. Permissions → Repository → **Contents: Read-only** (Metadata se añade solo). Ningún otro permiso. «Where can this GitHub App be installed?»: **Only on this account**.
3. Crear, copiar el **Client ID** y, en «Private keys», **Generate a private key** (descarga un `.pem`).
4. **Install App** → tu cuenta → **Only select repositories**: `agencia-clinicas`, `iabogadosmarketing`, `proximidad`.
5. En Dev-orchestrator → Settings → Secrets and variables → Actions: variable `ORCH_APP_CLIENT_ID` con el Client ID y secreto `ORCH_APP_PRIVATE_KEY` con el contenido completo del `.pem`. Borrar el `.pem` descargado.

No hay PAT ni escritura: publicar la rama y la PR sigue haciéndolo el coordinador. El workflow crea el token en los dos trabajos que descargan el repositorio y lo revoca antes de llamar a Claude. Si falta la configuración, el intento falla y **consume el `task_id`**: configurar antes de armar. El código propuesto y el resultado quedan en los logs de este repositorio privado.

## Modificar archivos existentes

Solo si el manifest nombra cada ruta en `update_files` con el SHA-256 de su contenido en `base_sha`; sin esa clave el manifest solo crea archivos, como antes. Aprobar su digest autoriza esas rutas y nada más. No cambian el workflow, las credenciales ni los permisos.

- Máximo 2 archivos `.ts`, `.tsx` o `.py` por encargo. Con `"edit_format": "replace-v1"` en el manifest (lo pone `prepare.py` en toda actualización), Claude devuelve sustituciones `{old, new}` en lugar del archivo entero: cada `old` debe aparecer exactamente una vez en el original, sin solaparse, máximo 20. El paso de evidencia las aplica sobre la copia con preimagen comprobada y entrega archivos completos al verificador, que no cambia. Cualquier duda rechaza el intento; `repair` vuelve al archivo completo. Sin la clave, el formato anterior. Aún sin run real en este formato. Una actualización necesita además una prueba **nueva**: para modificar, en la práctica, un archivo de código y su prueba.
- Nunca se modifican pruebas existentes, dotfiles y `.github`, `scripts/`, `migrations/`, rutas con `middleware`, `auth`, `security`, `secret`, `credential` o `deploy`, `*.config.*`, `*.d.ts`, ni las políticas del orquestador. JSON, YAML y lockfiles quedan fuera por sufijo. Sin borrados, renombrados, symlinks, submódulos ni cambios de modo.
- Las rutas protegidas se rechazan también para archivos nuevos, salvo las rutas de nuevas pruebas válidas (sin excepciones para rutas de seguridad, configuración o control). Los módulos ledger, critic y planner quedan protegidos. La puerta rechaza caducidades superiores a 14 días respecto al comentario o a la hora de validación.
- La puerta comprueba la preimagen antes de llamar a Claude. La verificación exige: la suite original intacta sobre la base y sobre el resultado, la prueba nueva correcta con el cambio y **fallando sobre el código base**. Un refactor sin cambio de comportamiento no se puede verificar así.
- Publicación (coordinador, sin red ni LLM), sobre un clon limpio en `base_sha`, con `LOG` = `gh run view RUN --log`:

```bash
python3 .github/pilot/dispatch.py apply CLON MANIFEST LOG origin/main   # se detiene si el archivo cambió en main
python3 .github/pilot/dispatch.py check CLON MANIFEST LOG orch/TASK_ID  # tras confirmar: diff y blobs exactos
```

El run 51280408572 modificó `orchestrator/store.py` (PR #31). El coordinador hace lo mismo en un paso: `python3 .github/pilot/coordinator.py materialize TASK_ID --checkout CLON` ([manual](manual.md)).

### Tarea preparada: `ibf-lead-lines-1` (congelada)

**No armar ni despachar:** el propietario suspendió los encargos de otros proyectos el 2026-12-23.

Corrige que `nombre`, `despacho` y `web` del formulario de captación de iBufetes conserven saltos de línea, con lo que un envío puede falsificar líneas del aviso interno (texto plano, un campo por línea). Impacto: fiabilidad de los datos de los leads. Riesgo bajo: un archivo de validación y una prueba nueva; `mensaje` no cambia. Caduca el 2027-01-05, **sin armar**. Comando en la issue 19, tras fusionar:

```
/dispatch ibf-lead-lines-1 51af4d928e3813ee8ea3a2995869ef49a071a9638063fabb4e1e5088764b6a13
```

## Tarea histórica: `ibf-cookie-tests-1` (ejecutada; no repetir)

Pruebas para `cookieSettings.ts` en `iabogadosmarketing`. Ejecutada en run 51267912847. Manifest histórico en `.github/pilot/tasks/`; no armar ni repetir. Comando conservado solo como evidencia:

```
/dispatch ibf-cookie-tests-1 798fb56686a223330545786308460ed3a3a3b0f5e13c02a95817418dc573a4db
```

## Primera tarea: `preflight-cli-1`

Ejecutada el 2026-12-23 (run 51255798935, PR #21); no admite otro intento. Comando, en la issue 19 y sin nada más (caduca el 2027-01-06):

```
/dispatch preflight-cli-1 1024397351aa046671426ce0ce99f0e7ca40b6466133042c6deab2329e0ea655
```

El digest es el SHA-256 del manifest: `sha256sum .github/pilot/tasks/preflight-cli-1.json`. Cualquier cambio en él invalida la aprobación.

## Manifest

Fija la TaskSpec completa (repo, SHA base, permisos, archivos, turnos, tiempo, modelo), la caducidad, los archivos de contexto con su SHA-256, los 1 o 2 archivos `.py` nuevos permitidos, sus límites de tamaño y los casos de aceptación. La puerta lo pasa por `validate`, `compile_prompt` y `select`, y bloquea si el perfil autorizado es distinto de Sonnet 5.6/medium. El prompt que recibe Claude es el compilado.

Para otra tarea de bajo riesgo: añadir otro manifest con un `task_id` nuevo, revisarlo e incorporarlo, y armar su digest.

## Fases (referencia histórica; nuevas ejecuciones no autorizadas)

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

El código generado nunca se ejecuta en el trabajo que tiene OAuth. En `verify` se ejecuta en un contenedor (imagen fijada por digest: `distroless` de Python 3.11 o Node 24): sin red, código y raíz de solo lectura, usuario sin privilegios, sin capacidades, con límites de memoria, CPU, procesos, tiempo y salida, sin socket de Docker, sin variables del runner y sin `.git`. Antes se sondea; si la sonda falla, el estado es `blocked_no_isolation`, no se ejecuta nada y publicar exige revisión y autorización aparte.

Límites de esa garantía:
- Es un contenedor, no una máquina virtual: comparte el núcleo del runner, que es desechable y no tiene secretos.
- Las pruebas nuevas y la suite existente pueden importar código generado, especialmente en actualizaciones. Python exige un informe de finalización del runner con los identificadores de pruebas descubiertas y terminadas; compara la suite existente con la base limpia. Un resumen textual y una salida anticipada no bastan. El informe se produce en el mismo intérprete que el código evaluado y **no es una garantía contra manipulación deliberada**. Los casos CLI del manifest se juzgan desde fuera, y la revisión independiente del diff sigue siendo necesaria.
- Node/TypeScript conserva una limitación: `node_verify.py` interpreta los totales TAP de procesos que ejecutan código evaluado. No acredita por sí solo la finalización ni las identidades de las pruebas frente a falsificación deliberada. No considerar ese resultado prueba de seguridad independiente; revisar el diff y usar casos externos de aceptación antes de confiar en una actualización.

## Lo que no está comprobado

- Runs históricos acreditados: 51255798935 (PR #21), 51267912847 (multiproyecto) y 51280408572 (actualización, PR #31). No equivalen a autonomía de extremo a extremo. Edición parcial y publicación reanudable necesitan su propia evidencia; estado vivo en CHECKPOINT DVS.
- `via_app` identifica el conector, **no a Dot**. Comentarios de ChatGPT acreditados en runs históricos; la separación de identidad/autorización sigue pendiente (DVS-01). No sustituir remitentes ni afirmar un handoff nuevo sin evidencia.
- El control de intento único depende del historial de runs, que caduca. Retirar la variable reduce riesgo pero no sustituye un registro autoritativo duradero. DVS-14 sigue parcialmente abierto.
