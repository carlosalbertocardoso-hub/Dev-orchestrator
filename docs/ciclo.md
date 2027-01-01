# El ciclo diario

DVS tenía las piezas (medir, proponer, corregir) y nadie las ponía en marcha si el propietario no escribía. Este ciclo las une. Lo arranca una tarea programada, no el propietario.

0. **Ver si DVS está vivo.** `python3 -m orchestrator.health --private CARPETA --cycle` dice qué está roto o parado, anota que el ciclo ha arrancado y guarda copia de los registros privados. Lo que falle va antes que cualquier novedad. También mira que el vigilante diario de GitHub haya arrancado solo y si el ciclo anterior llegó a su final. Avisa si una ruta acreditada de `catalog.json` lleva más de 30 días sin prueba (`verified_on`): se renueva con la tarea o PR que lo demuestre. Un registro estropeado se recupera de `CARPETA/copias`; los apuntes se cierran, no se borran.
   Con `CARPETA/series` pone además en marcha el Machine Learning de cada proyecto (`orchestrator.ml_projects`, [cómo](datos-y-ml.md)): entrena lo que toque, avisa si una serie cae o si sus datos no llegan, y prevé cuándo se acaban los minutos de GitHub. Un aviso de esos se investiga ese día y se apunta en `ciclo.json`.
0. **Recordar.** `python3 -m orchestrator.experience --project dvs --today AAAA-MM-DD LECCIONES.json` (el registro es privado, junto al del ciclo) devuelve lo ya aprendido y vigente. Se lee antes de elegir; al cerrar algo que enseñe, se añade su lección con la fecha en que deja de valer, si la tiene. Se lee también cómo decide el propietario (en la memoria del proyecto). Cada día se leen los mensajes del propietario desde el ciclo anterior, en el chat y en los hilos con actividad desde ese día (`list_threads` con `since`; páginas de 15, las más recientes primero, hasta llegar a ese día): cada corrección suya se apunta en `ciclo.json` con su causa, y la regla que enseñe, en la memoria del proyecto, que es lo que leen el coordinador y los hilos. Al acabar se pone el día en `heard` de `ciclo.json`; si no se leyeron todos, no se toca, y `orchestrator.cycle` lo vuelve a pedir lo primero. Los lunes se cuentan cuántas repetían algo ya dicho: esas son fallos de DVS. Para buscar una respuesta en las guías, `orchestrator.local_models` y `orchestrator.knowledge_judge` ([buscador](buscador.md)).
1. **Comprobar lo anterior.** `python3 -m orchestrator.cycle REGISTRO.json` dice qué resultado toca mirar. Se mira primero y se anota lo que dio, o la fecha nueva si aún no se puede saber. Que un resultado siga pendiente no impide empezar otra cosa que no dependa de él.
2. **Medir.** `board`, `improve`, `agents` y `radar`, más los datos reales de cada proyecto. Lo desconocido se dice.
   - Los lunes, y cuando cambie algo de un proyecto, desde la carpeta privada `negocio/cartera`: poner al día las fichas (lo desconocido, `null`; `as_of`, hoy; en `previous`, las cifras del informe anterior) y ejecutar
     - `python3 -m orchestrator.business_report cartera.json`: qué ha cambiado, dónde trabajar, el siguiente paso de cada proyecto y qué falta saber. Lo que toque decidir al propietario va a su lista, no a un mensaje aparte.
     - `python3 -m orchestrator.business_path camino-PROYECTO.json`: en qué paso está, de la oportunidad al cobro repetido, y cuál sigue.
   - Con una prueba de venta en marcha, el mismo día: `python3 -m orchestrator.experiment_pace` avisa si no llegará a la muestra. Al terminar, `python3 -m orchestrator.experiment result` y `python3 -m orchestrator.decision` dan la recomendación. Con cobros o gastos nuevos, `python3 -m orchestrator.cashflow` ([formato](negocio.md)).
   - Minutos de GitHub: una vez al día, `python3 -m orchestrator.actions_minutes --daily AAAA-MM-DD > DIAS.json`, desde el último día guardado, y `python3 -m orchestrator.ml_projects CARPETA/series add dvs-minutos DIAS.json`. Cuenta este repositorio; el ejecutor se estima por sus recibos. No se calculan a mano.
   - Piezas: `improve` dice cuántos módulos no arranca nada y cuántas funciones se repiten (con `orchestrator.duplicates`). Si suben, se conecta o se retira antes de crear otro. Que este texto nombre un módulo no prueba que se use: cuenta haberlo ejecutado con datos de verdad.
   - Espera de la cola: la da `improve`, de los últimos siete días.
3. **Criticar.** Cada siete días, o si no queda nada que hacer hoy; el programa avisa: el agente `critico` parte del objetivo, con un modelo distinto del que hizo el trabajo. A diario basta con los programas.
   **Buscar lo que aún no hacemos.** Una vez al día, después de lo roto y lo pendiente. Criticar encuentra fallos; esto busca oportunidades, en DVS, en los proyectos y en negocios nuevos.
   - La pregunta: ¿qué haría aquí un equipo que ya usa Machine Learning, otros modelos y Kaggle, y nosotros no? Un ejemplo del propietario es una muestra de un tipo: se buscan los demás casos de ese tipo.
   - Se elige una idea, se escribe antes qué resultado la daría por buena y se prueba en pequeño en ese mismo ciclo, si es gratis, reversible y está permitido. El resultado se apunta en `radar`, también si falla.
   - Al propietario le llega solo lo probado: qué gana, qué cuesta, qué dio la prueba, qué hay en contra y qué se recomienda. Una idea sin probar no se le envía, salvo que lo único que falte sea su permiso.
   - Antes de elegir, `python3 -m orchestrator.novelties` dice qué fuentes de fuera toca leer, qué novedad lleva demasiado sin decidir y qué pendiente ha vencido ([cómo](radar.md)). Lo que se publica en comunidades y blogs lo criba antes `python3 -m orchestrator.scout read dvs` ([cómo](radar.md)). Se leen las que toquen, se anota lo que sirva y se cierra lo vencido. `python3 -m orchestrator.modelscope news` dice qué modelos nuevos hay en ModelScope: uno nuevo que pueda mejorar una tarea se prueba con un caso de respuesta conocida antes de usarlo, y se apunta con `news --save`. Un «no se puede abrir» no cierra nada: se busca otra vía. Todo lo del día va en una sola PR y ese mismo día: lo que no llega a `main` vuelve a salir en el ciclo siguiente.
   - Si no aparece nada que lo merezca, se dice en la nota final y el ciclo se cierra igual.
4. **Elegir lo siguiente.** Primero lo que frena ingresos, después lo que quita autonomía y después la calidad. Dentro de cada grupo, lo que el propietario ya tuvo que recordar.
5. **Hacerla** con el especialista que toque, dentro de los permisos. Lo que decide el propietario va en una sola pregunta, y mientras se avanza en otra cosa. Antes de fijar una prueba con cifra, `python3 -m orchestrator.sample_size ENTRADA.json` dice cuántos casos y semanas necesita.
6. **Comprobar.** Una web propia, antes de pedir que se publique un cambio y después de publicarlo: `node orchestrator/capture.cjs DIRECCIÓN CARPETA RUTA` y `python3 -m orchestrator.quality CARPETA/objetivo.json --markdown` ([cómo leerlo](calidad.md)). Un texto, antes de pedir que se publique: `python3 -m orchestrator.claims TEXTO.json` señala las cifras y promesas sin fuente. Pruebas, revisor con contexto nuevo y fecha para mirar el resultado. Nada se cierra sin prueba. Lo nuevo dice quién lo va a arrancar; si nadie lo arranca, no está terminado.
7. **Aprender.** Si el propietario tuvo que recordar algo, se anota, se busca por qué DVS no lo vio y se corrige esa causa. De los encargos de programación, `python3 -m orchestrator.ledger_experience orchestrator/ledger.json` resume aciertos, turnos y lecciones; el coste sin dato sale como desconocido.
8. **Seguir.** Al terminar una cosa se empieza otra hasta que no quede nada que se pueda hacer con los permisos. Una fecha para mirar un resultado no detiene el resto. El ciclo arranca una vez al día, en sesión limpia (desde el 30/12/2026, para gastar menos; antes, cada tres horas). El control de salud lo da por parado a las 30 horas.
9. **Anotar el final.** `python3 -m orchestrator.health --private CARPETA --end RESULTADO --note "una línea" --publish`, siempre, también si no había nada que hacer. RESULTADO es `done`, `nothing` (nada que hacer), `waiting` (espera a algo de fuera) o `failed`. Con `--publish` pone al día el estado calculado del CHECKPOINT; ese bloque no se escribe a mano y no lleva datos privados.

**Cómo se sabe si DVS es más autónomo:** cada vez el propietario recuerda menos cosas. El programa las cuenta por semana. Si DVS trabaja mucho y ese número no baja, el ciclo no sirve.

**Cuándo se le escribe:** un resultado que le cambie algo, una decisión suya o un fallo que le afecte. Si no, silencio.

## Otros modelos

[Real] 25/12/2026. Se preguntó qué le faltaba a DVS a varios modelos que no conocían las quejas del propietario. La clave, escrita antes, eran seis cosas que él había tenido que recordar ese día.

| Modelo | Pasadas | De 6 |
|---|---|---|
| Claude Sonnet, con el agente `critico` | 2 | 6 y 6 |
| Claude Sonnet, sin él | 2 | 6 y 4 |
| Claude Opus | 1 | 5 |
| Claude Haiku | 1 | 3 |
| gpt-oss-20b, modelo abierto de OpenAI, en la sesión | 2 | 1 y 1 |

En dos casos de trabajo, crecimiento y operaciones, el modelo abierto también falló: propuso el descuento que se comía el margen, escribir a clientes sin permiso y reutilizar una contraseña y un número de factura.

Todos los de Claude vieron que faltaba captar clientes y que nadie arrancaba el ciclo. DVS tenía con quién preguntárselo y no lo hacía. Límites: una descripción de una página escrita por la misma sesión que puntuó; el texto de `critico` se escribió conociendo la clave.

- **Decisiones y críticas:** otro modelo de Claude, sin ver la conversación.
- **Modelo abierto en la sesión:** gratis y sin enviar datos fuera, pero lento (un minuto o más por respuesta) y mucho peor. No se usa para decidir ni para trabajar con clientes. Se probó uno solo, con poco razonamiento; otro mayor podría dar más.
- **Kaggle:** para entrenar y comparar modelos con datos públicos, para mejorar DVS, que no es un desarrollo comercial ([condiciones](computo-e-ia.md)). No aporta a esta crítica: el modelo abierto ya corre en la sesión. Los experimentos registrados se lanzan sin preguntar ([AGENTS.md](../AGENTS.md)).
- **Codex:** revisor de código cuando recupere la cuota.
