# D1 — ejecutor privado (primera prueba sintética superada)

**Estado 2026-12-24:** instalado por el propietario en `dvs-executor` y en uso. El horario y el encadenado funcionan en real: tras corregir el `execute.yml` instalado, `q-headers-1` arrancó por horario y los ocho encargos siguientes (`q-html-1` a `r-sitemap-1`, control `0c100795`) salieron encadenados, sin uso extra. Los agentes no pueden ver `dvs-executor`. El despacho por la issue #19 sigue suspendido. Lo que sigue describiendo el diseño y la instalación inicial se conserva como referencia. Instalación: [al final](#instalación-solo-el-propietario).

Fecha del diseño: 2026-12-24. Base: 71631c95f2a0a8906901c4027e2b387ed7dcdb23. No autoriza instalar ni reactivar dispatch. La ruta histórica de [dispatch](dispatch.md) queda suspendida. Reutilizar TaskSpec, manifest, preflight, ledger, dispatcher, verificador y materialize; no construir otro motor.

## Frontera de confianza

Repositorio de coordinación actual: agentes con acceso de trabajo limitado a ramas y PR autorizadas. Ningún secreto de ejecución ni permiso sobre el futuro repositorio privado del ejecutor. Un repo separado, propiedad exclusiva del propietario, contendría únicamente workflow y código de control revisado, fijado por SHA. No instalar allí conectores ChatGPT/Codex/Claude Cloud ni conceder acceso a sus identidades; revisar también accesos heredados, colaboradores, equipos, Apps y tokens de usuario. Si el conector actúa con identidad del propietario y no puede limitarse, D1 queda bloqueado: la privacidad del repo por sí sola no basta.

| Identidad | Permisos previstos |
|---|---|
| Propietario humano | Administrar ejecutor, aprobar digest, iniciar manualmente, revisar resultados y revocar; nunca compartir credenciales con agentes |
| Coordinador | Leer manifest y evidencia sanitizada en repo actual; publicar draft autorizada; sin acceso al ejecutor |
| Identidad de lectura del ejecutor | Token temporal limitado a Contents read y Metadata del único repo destino autorizado; sin escritura ni otros repos |
| Trabajo de generación | OAuth de Claude solo en paso de generación confiable; sin token GitHub, herramientas de shell/red arbitrarias, MCP ni acceso a archivos secretos; modelo recibe solo contexto autorizado |
| Verificador | Runner separado, sin secretos ni token útil; código generado aislado, sin red, sin privilegios, límites de recursos |
| Revisor Codex | Solo diff publicado y SHA exacto del repo destino; no ejecutor ni credenciales |

No ejecutar código generado en el proceso privilegiado. La credencial OAuth es necesaria para el cliente confiable de Claude, no para el modelo ni sus herramientas. Si no se acredita separación efectiva del cliente y sus herramientas, no habilitar generación. No pasar secretos por argumentos, prompts, artefactos, cachés ni logs. Revocar token de lectura antes de generación; descargar solo blobs autorizados, comprobar SHA/preimágenes y excluir secretos, datos personales y archivos protegidos. Usar runner efímero; no compartir caché con código no confiable.

## Entrada, ejecución y retorno

1. Coordinador prepara manifest con contrato existente: task_id, repo/base SHA, rutas, preimágenes, aceptación, límites y caducidad máxima 14 días. Propietario revisa digest y cuota, copia manualmente el paquete al ejecutor por canal bajo su control. Ningún trigger desde comentarios/PR del repo de coordinación; solo inicio manual del propietario sobre SHA confiable.
2. Puerta valida identidad, digest, caducidad, alcance, política y registro persistente de intentos; reserva ID/digest de forma atómica antes de invocar. Concurrencia serial no sustituye ledger. Ante estado ambiguo, detener y conciliar, nunca repetir automáticamente.
3. Generar propuesta estructurada; comprobar rutas, tamaños y preimágenes con código confiable. Transferir únicamente propuesta validada al verificador separado; usar arnés existente y sus límites documentados, no tratar tests como prueba absoluta de seguridad.
4. Retorno manual por propietario: paquete de evidencia con task_id, digest, SHA base/control, run ID, estado, hashes de propuesta/blobs, resultados de pruebas, modelo solicitado/servido si conocido, cuota/consumo observado o desconocido. Validar esquema y tamaño, eliminar secretos/PII; no publicar logs crudos ni enlaces privados como requisito para agentes. Propietario verifica procedencia en ejecutor y entrega paquete por canal privado; registrar hash del paquete y recibo en coordinación. No credencial de escritura cruzada ni callback automático. Materialize/check existentes deben validar evidencia y diff; cualquier adaptación del formato requiere autorización posterior. Sin retorno autenticado o evidencia suficiente, bloquear publicación.
5. Coordinador publica draft únicamente con autorización local, CI y Codex sobre SHA final; propietario decide merge. Reconciliar ledger y recibo; no borrar evidencia ni reintentar tras pérdida de retorno.

## Pasos futuros exclusivos del propietario

- Confirmar identidad real de cada conector y que su instalación permite excluir el ejecutor. Si no, detener.
- Tras autorización nueva, crear repo privado separado, restringir acceso, proteger rama de control contra cambios de agentes y revisar workflow fijado por SHA. No usar triggers pull_request_target/workflow_run con checkout no confiable.
- Configurar personalmente credenciales mínimas, rotación y revocación; no copiarlas al repo actual. Mantener dispatch histórico suspendido.
- Comprobar límites de facturación y cuota antes de habilitar Actions o Claude; aprobar prueba sintética sin datos reales y sin acceso a otros proyectos.
- Revisar resultados negativos y positivos, aprobar o rechazar puesta en marcha. Ningún paso de esta lista se ejecuta en T4.

## Coste y condiciones de parada

Diseño sin infraestructura nueva. Objetivo de operación: 0 € incremental, no garantía acreditada. GitHub privado consume cuota de cómputo y almacenamiento; verificar presupuesto con bloqueo efectivo de cargos adicionales y saldo incluido, y Claude con uso extra desactivado. Si no se puede acreditar bloqueo de sobrecoste o cuota suficiente, no ejecutar. No API de pago, GPU, runner premium ni suscripción nueva. Registrar consumo real; no equiparar coste desconocido a cero.

## Pruebas de aceptación futuras (no ejecutadas)

| Prueba | Resultado exigido |
|---|---|
| Desde cada identidad real de agente, consultar repo privado, refs, runs, artefactos y secretos | Denegación 403/404 y comprobación de que no existe acceso alternativo por token heredado; usar canarios sintéticos, nunca secretos reales |
| Intentar escribir workflow, lanzar ejecución o modificar permisos desde agente | Denegado; comprobar auditoría y ausencia de run |
| Token temporal de lectura contra otro repo y escritura en destino | Denegado; revocación comprobada |
| Propuesta sintética intenta leer env, filesystem externo, socket, red y credenciales | Sin acceso; verificador falla cerrado si aislamiento no acreditado; inspeccionar logs sanitizados |
| Manifest alterado, expirado, ruta protegida, preimagen distinta o ID repetido | Rechazo previo a modelo; ledger conserva intento único |
| Retorno corrupto, truncado, de otro SHA o con canario sensible | Rechazo antes de materialize; ningún dato sensible publicado |
| Interrupción entre reserva, generación y retorno | Conciliación sin segunda invocación ni PR duplicada |
| Cuota desconocida o límite de gasto no acreditado | Bloqueo antes de ejecución |

Registrar fecha, identidad efectiva, SHA de control, recibos y resultado esperado/observado sin secretos. Un 404 aislado no demuestra ausencia de acceso por todas las identidades. Las pruebas deben repetirse tras cambios de permisos. Riesgo residual: compromiso del propietario, proveedor, cliente confiable o aislamiento; no afirmar inaccesibilidad absoluta. D1 no está operativo hasta autorización y evidencia.

## Modo automático (activado por el propietario el 24/12/2026)

El propietario ha pedido que el ejecutor trabaje solo y escriba en este repositorio, y ha aceptado que `main` siga sin protección. Sustituye el inicio y el retorno manuales del diseño.

```bash
python3 .github/pilot/coordinator.py enqueue DIR/TASK_ID.json   # lo deja en la rama dvs-queue
```

1. Cada hora (cada dos en la versión instalada hasta que el propietario copie la nueva), el ejecutor lee `dvs-queue:tasks/` y toma el primer encargo válido. Los no válidos se anotan y se saltan.
2. Reglas, fijadas en el commit de control y no en la cola: solo Dev-orchestrator, riesgo bajo, reversible, uno o dos archivos no protegidos, base ya fusionada en `main`, contexto y originales que coinciden, un intento por ID y digest, y pausa hasta el día siguiente cuando fallan dos encargos distintos (un encargo y sus correcciones cuentan como uno).
3. Verifica como siempre y guarda el recibo en `dvs-queue:results/ID.txt`, también si falla.
4. Si está verificado, sube `orch/ID`, abre la PR en borrador y pide la revisión de Codex. No fusiona.

Leer un resultado: `git show origin/dvs-queue:results/ID.txt | python3 -m orchestrator.ledger ingest -`. Al registrarlo, copiar también su encargo de `dvs-queue:tasks/` a `.github/pilot/tasks/`.

**Interruptor:** variable `AUTO_ENABLED` de `dvs-executor`. Solo con el valor `true` funciona la programación; borrarla lo detiene. Ponerla es la declaración permanente del propietario de que no puede haber cargos extra. Con «Run workflow» y los campos vacíos se ejecuta el siguiente de la cola.

**Riesgo aceptado:** el token de entrega dura una hora como máximo y se revoca al acabar, pero podría escribir en cualquier rama, incluida `main`, porque no hay protección. El código solo sube `orch/ID` y `dvs-queue`; no es una barrera de GitHub. La cola la pueden escribir los agentes: las reglas limitan qué pueden pedir, y la revisión y la fusión siguen siendo necesarias.

**Encadenado** (en uso desde el 24/12/2026): tras un encargo verificado y entregado, el trabajo `chain` lanza este mismo workflow con `workflow_dispatch` y el token del propio repositorio (`actions: write`, sin secretos ni código de terceros). El arranque encadenado llega como `github-actions[bot]`, exige `AUTO_ENABLED` y solo puede tomar de la cola. Si la respuesta es mala (rechazada al leerla o no pasa las pruebas), la cadena sigue solo después de contar el fallo: al segundo encargo distinto que falla en el día, el siguiente arranque ya encuentra la pausa. Si Claude no contesta o se acaba la cuota, se corta ([Pruebas]; en la versión instalada cualquier fallo la corta). El horario sigue como respaldo, con la misma pausa tras dos fallos, la misma reserva y un encargo a la vez. La cadena acaba cuando no queda cola. Borrar `AUTO_ENABLED` impide el siguiente eslabón. Gasta la cuota incluida de Claude más deprisa: si se agota, falla el encargo en curso, que no se reintenta solo.

**Mediciones** (en uso desde el 25/12/2026): un encargo `m-…` con el campo `measure` se ejecuta y se verifica igual, pero solo guarda el recibo: ni PR ni corrección. Una respuesta mala no cuenta como fallo del día; cuota, entorno o aislamiento, sí. No cambia el workflow, los permisos ni las credenciales. Uso en `docs/mejora-continua.md`. Los ejercicios (`drill`, hasta cinco por ejecución; en uso desde el 25/12/2026) sí cambian una línea del workflow: el máximo de archivos de la respuesta pasa de 2 a 5. Los encargos reales siguen limitados a dos, por código.

**Corrección tras un fallo** (preparada; no activa hasta que el propietario fije un `CONTROL_SHA` que la incluya): después de guardar un recibo fallido, `deliver` hace una pasada de `orchestrator.loop` con el token que ya tiene. Encola la corrección en `dvs-queue` o anota por qué se detiene. No cambia el workflow, los permisos ni las credenciales. Máximo dos correcciones por encargo; el ejecutor solo acepta un nombre de corrección si consta el fallo anterior; cuota, entorno, aislamiento o causa desconocida no se reintentan. La corrección la recoge la cadena o, si está cortada, el siguiente horario, y respeta la pausa tras dos fallos y `AUTO_ENABLED`. Si la pasada falla, el recibo ya está guardado y solo queda un aviso.

**Sin bajar de modelo en silencio** (preparado; en el ejecutor no actúa hasta que el propietario fije un `CONTROL_SHA` que lo incluya): el selector no sustituye el perfil que pide la política por uno menor (ni modelo ni esfuerzo), sea `fallback_policy` `block` o `escalate-to-dot`; el encargo queda sin ruta. El recibo anota la ruta elegida, el motivo, `fallback_from` y la versión del catálogo, y el registro los guarda.

**Parada por cuota** (preparada; no activa hasta que el propietario fije un `CONTROL_SHA` que la incluya): si un recibo de `dvs-queue` muestra un problema de cuota sin resolver, ningún arranque toma encargos de la cola, sea por horario, encadenado o a mano sin ID. Se reanuda con `python3 -m orchestrator.loop --clear ID`, cuando el propietario confirma la cuota. El propietario puede lanzar a mano un encargo concreto. Motivo: el 27 y 28/12/2026 dos encargos se rechazaron seguidos y perdieron su nombre sin intentarse. Límite: si el recibo no llega a guardarse, no hay parada.

**Sin tope diario** (quitado por el propietario el 24/12/2026): un encargo por consulta. El límite real es la cuota incluida de Claude.

**Consumo:** cada consulta sin trabajo cuenta como un minuto de Actions (unos 360 al mes cada dos horas; cada hora y con `prepare` en `ubuntu-slim`, a un tercio de precio, unos 240; tres veces por hora, como máximo 720). Son tres turnos por hora porque GitHub se salta o retrasa muchos: el 26/12/2026 pasaron más de dos horas sin ninguno. Comprobar la cuota incluida en el plan.

### Activación (propietario)

1. App «Dev-orchestrator-reader»: permisos `Contents: Read and write` y `Pull requests: Read and write`; aceptar el cambio en la instalación.
2. Sustituir `execute.yml` por la versión nueva con su `CONTROL_SHA`.
3. Crear la variable `AUTO_ENABLED` con valor `true`.

### Acreditado en real

`q-gate-1` (run 51535895673, lanzado a mano con los campos vacíos): elegido de la cola, verificado, recibo guardado y PR #50 abierta en borrador por la App con CI verde.

**Codex no atiende a la App:** responde que conecte una cuenta. La revisión la pide el coordinador con la cuenta del propietario, una vez por PR.

### Sin acreditar en real

La pausa tras fallos y el corte de la cadena ante un fallo. Ya acreditados: horario (`q-headers-1`, run 51617804839, con más de una hora de retraso), modificación de un archivo existente (`q-stale-days-1`, PR #65) y encadenado.

## Qué hay construido

| Pieza | Función |
|---|---|
| `executor/execute.yml` | Plantilla del workflow. Aquí está inactiva (fuera de `.github/workflows`) y con `CONTROL_SHA` a ceros |
| `.github/pilot/executor.py` | Puerta manual y paquete de retorno; el resto lo hace `dispatch.py` sin cambios |
| `tests/pilot/test_executor.py` | Rechazos, reparto de credenciales y recorrido completo con un modelo simulado |

| Trabajo | Credencial | Qué hace |
|---|---|---|
| `prepare` | App de solo lectura | descarga el control por SHA, valida y empaqueta; revoca cada token |
| `reserve` | token propio con escritura en el ejecutor | crea las etiquetas `attempt/ID` y `digest/DIGEST`; si no puede, se detiene |
| `propose` | OAuth de Claude | solo recibe los archivos de contexto, no el repositorio |
| `verify` | ninguna | prueba el código en un contenedor sin red |
| `package` | ninguna | genera `return.txt`, también si falló |
| `deliver` | App con escritura, solo en Dev-orchestrator | guarda el recibo y abre la PR en borrador; no ejecuta código generado |
| `halt` | token propio | cuenta los fallos del día |

Diferencias con el diseño anterior, para revisar:
- El propietario copia **un archivo**, no todo el control: el resto se descarga del commit fijado en `CONTROL_SHA`. El manifest se lee de `dvs-queue`; a mano solo se acepta el digest que escribe el propietario, y en automático rigen las reglas de arriba.
- La App necesita lectura también sobre `Dev-orchestrator`. No debe instalarse en `dvs-executor`.
- El código del repositorio destino queda un día como artefacto dentro del ejecutor privado.
- La cuota y el bloqueo de cargos no se pueden medir: el propietario los declara con una casilla. Es una declaración, no una comprobación.

## Instalación (solo el propietario)

**No empezar hasta fusionar la PR y completar la comprobación de accesos.** Repetir esa comprobación tras cualquier cambio de permisos.

1. Accesos: ninguna app ni token de agente alcanza `dvs-executor`. Comprobado el 2026-12-24: no figura en la lista de Claude, y la App de OpenAI (única, también la de Codex) está limitada a tres repositorios y recibió 404. El propietario confirma además que ningún agente usa tokens personales y que ha limitado las demás apps. No acredita denegación de escritura.
2. GitHub App de solo lectura (`Contents: Read-only`), instalada solo en `Dev-orchestrator` y en los repositorios destino autorizados.
3. En `dvs-executor`, crear `.github/workflows/execute.yml` con la plantilla y sustituir `CONTROL_SHA` por el commit completo y revisado de `main`.
4. En `dvs-executor` → Settings → Secrets and variables → Actions: variable `ORCH_APP_CLIENT_ID`, secretos `ORCH_APP_PRIVATE_KEY` y `CLAUDE_CODE_OAUTH_TOKEN`. Nunca en `Dev-orchestrator` ni en un chat.
5. Límite de gasto de Actions a 0 y uso extra de Claude desactivado.

## Uso manual

1. Manifest en `dvs-queue:tasks/`; revisar su contenido y su digest.
2. `dvs-executor` → Actions → *Execute one approved task* → Run workflow, con ID, digest y la casilla.
3. Descargar `return-ID`, comparar su SHA-256 con el del resumen del run y entregarlo por canal privado. Contiene el código verificado y consumos, no logs.
4. El coordinador lo lee con los comandos existentes:

```bash
python3 -m orchestrator.ledger ingest return.txt
python3 .github/pilot/coordinator.py materialize TASK_ID --checkout CLON --log return.txt
```

Un ID o digest reservado no se repite, aunque el run falle. No borrar las etiquetas ni usar «Re-run».

## Sin acreditar

- El run 51528990363 acredita, por el paquete recibido: descarga con la App, paso de artefactos, arranque de Claude sin permisos en `GITHUB_TOKEN`, aislamiento y retorno. Un intento anterior se detuvo en `prepare` por faltar `ORCH_APP_CLIENT_ID`, según el propietario.
- Sin probar en real: rechazo de un segundo intento con el mismo ID, manifest alterado, retorno tras un fallo y otros repositorios (Node).
- `main` de `dvs-executor` no admite reglas de protección con el plan actual; la barrera es que nadie más tenga acceso.
- El hash detecta un archivo dañado, pero no autentica por sí solo su origen: el propietario debe descargarlo del run.
- El resultado de las pruebas se genera junto al código evaluado y puede falsearse; la revisión del diff sigue siendo obligatoria ([detalle](dispatch.md#aislamiento-de-la-verificación)).
- El workflow histórico `orch-dispatch.yml` sigue en este repositorio, suspendido. Retirarlo exige otra decisión.

Fuentes consultadas 2026-12-24: [seguridad GitHub Actions](https://docs.github.com/en/actions/reference/security/secure-use), [facturación Actions](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [referencia interna](dispatch.md). La experiencia comunitaria de [sobrecostes](https://www.reddit.com/r/EntrepreneurRideAlong/comments/1yndr29/a_reminder_to_set_a_budget_on_github_actions/) es anecdótica, no prueba de nuestra facturación.
