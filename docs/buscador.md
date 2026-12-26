# Buscador con citas (fase P5)

```bash
python3 -m orchestrator.knowledge "pregunta" ARCHIVO...          # hasta tres pasajes, o ninguno
python3 -m orchestrator.knowledge_eval [--split tune|test] [--details]
```

Busca palabras en los documentos y devuelve pasajes con su origen. Si no hay base suficiente, no devuelve nada. No redacta respuestas ni usa modelos.

## Batería de 50 preguntas

Documentos y preguntas de una tienda de bicicletas inventada (`orchestrator/knowledge_battery.json`), que se pueden publicar. Las preguntas se escribieron antes de tocar el buscador. La mitad (`tune`) sirve para mejorarlo y la otra (`test`) solo para confirmarlo.

| Tipo | Preguntas | Se acierta si |
|---|---:|---|
| Con respuesta | 24 | El pasaje correcto está entre los tres |
| Sin respuesta | 14 | No devuelve nada |
| Ambigua | 5 | Muestra al menos dos de las opciones |
| Contradictoria | 4 | Muestra los dos documentos que discrepan |
| Con documento antiguo | 3 | Muestra el vigente y nunca el retirado |

## Resultado base (24/12/2026)

| | Ajuste | Prueba |
|---|---:|---:|
| Aciertos | 13 de 25 | 12 de 25 |
| Respuestas falsas | 0 de 7 | 0 de 7 |

El buscador callaba bien, pero también callaba demasiado: 11 de las 24 preguntas con respuesta se quedaron sin nada. Además devolvía títulos sin su contenido y tarifas retiradas.

## Mejoras y resultado (24/12/2026)

1. Cada pasaje lleva su encabezado, y un título solo ya no cuenta como respuesta.
2. Un documento con `status: superseded` en la cabecera nunca aparece. Se devuelve la fecha del documento.
3. Reconoce formas de una misma palabra: «repara», «reparaciones».
4. Las palabras raras pesan más, y las que no están en ningún documento, el doble en contra de responder.

| | Ajuste | Prueba |
|---|---:|---:|
| Aciertos | 21 de 25 (antes 13) | 18 de 25 (antes 12) |
| Respuestas falsas | 0 de 7 | 0 de 7 |

**Coste de la mejora.** Con los documentos reales de este repositorio se hicieron 40 preguntas ajenas («¿Quién inventó el teléfono?»). Antes callaba en todas; ahora devuelve pasajes en 1. La primera versión de la mejora fallaba en más y se corrigió por eso, después de haber mirado una vez la mitad de prueba: ya no es una confirmación limpia.

**Confirmación con preguntas nuevas.** Se escribió otra batería (`orchestrator/knowledge_battery_2.json`, una escuela de música inventada, 30 preguntas) con el buscador ya terminado, y se midió una sola vez:

| | Antes | Ahora |
|---|---:|---:|
| Aciertos | 11 de 30 | 16 de 30 |
| Con respuesta, encontradas | 3 de 16 | 5 de 16 |
| Respuestas falsas | 2 de 9 | 1 de 9 |

Mejora, pero sigue siendo flojo cuando se pregunta con otras palabras: calla en 11 de 16. Esta batería no se usa para ajustar nada; solo para comparar buscadores terminados.

**Lo que sigue sin resolver.** No entiende sinónimos («parking», «rebaja», «a distancia») ni deduce («mi hijo de 15 años»). Eso es lo que probaría la búsqueda por significado. Un pasaje relacionado tampoco garantiza que contenga la respuesta.

**Límites.** Son pocas preguntas, escritas por la misma sesión que mejora el buscador, y sobre documentos cortos. Sirven para comparar versiones, no para prometer un porcentaje con documentos reales.

## Comparación con la búsqueda por significado: probada y no adoptada

```bash
python3 kaggle/run_search.py --dry-run     # prepara el cuaderno; no usa Kaggle
```

El cuaderno, privado, en CPU y sin Internet, solo convierte los textos inventados en vectores con un modelo abierto (E5 multilingüe, licencia MIT) que adjunta Kaggle. La decisión se toma aquí, con `orchestrator/knowledge_semantic.py`:

- El umbral se ajusta con la batería de la tienda y se confirma con la de la escuela.
- Se comparan dos opciones: solo significado, y palabras primero con significado cuando aquellas callan.
- **Regla escrita antes de ver ningún vector:** se adopta solo si acierta al menos 4 preguntas más de las 30 y no da más respuestas falsas que la búsqueda por palabras.

[Real] Un lanzamiento el 24/12/2026, en Kaggle, con 0 € de coste. El cuaderno tardó más que la espera de 21 minutos y su resultado se recogió después, sin lanzarlo otra vez (run 51656858213).

| Confirmación, 30 preguntas | Aciertos | Con respuesta, encontradas | Respuestas falsas |
|---|---:|---:|---:|
| Palabras (la actual) | 16 | 5 de 16 | 1 de 9 |
| Significado | 17 | 5 de 16 | 0 de 9 |
| Palabras y después significado | 16 | 5 de 16 | 1 de 9 |

**Decisión: no se adopta.** Hacían falta 20 aciertos y la mejor opción tuvo 17. En la batería de ajuste, la combinación pasaba de 39 a 42 de 50, y esa ventaja no se repitió con preguntas nuevas. Se sigue con la búsqueda por palabras, que no necesita modelo.

**Qué no demuestra.** Solo se probó un modelo, con un umbral ajustado para no dar respuestas falsas; por eso calla en 11 de 16. No se ha comprobado si el pasaje correcto estaba entre los más cercanos por debajo del umbral. Otro umbral u otro modelo necesitan preguntas nuevas: estas ya se han usado para decidir.

## Segundo intento, con un modelo mayor: tampoco se adopta

[Real] 26/12/2026, en Kaggle, CPU, 0 € (run 51867658336). Modelo E5 multilingüe grande y 30 preguntas nuevas (`orchestrator/knowledge_battery_3.json`, un polideportivo inventado), escritas antes de calcular ningún vector. Misma regla: hacían falta 16 aciertos sin respuestas falsas.

| Confirmación, 30 preguntas | Aciertos | Con respuesta, encontradas | Respuestas falsas |
|---|---:|---:|---:|
| Palabras (la actual) | 12 | 2 de 16 | 0 de 9 |
| Significado | 10 | 1 de 16 | 0 de 9 |
| Palabras y después significado | 12 | 2 de 16 | 0 de 9 |

Un modelo mayor no lo arregla con este método: el umbral que evita respuestas falsas lo deja callado. Lo siguiente a probar es otra forma de decidir cuándo callar (por ejemplo, un modelo que lea la pregunta y el pasaje juntos), con preguntas nuevas.

## Tercer intento: un modelo que lee la pregunta y el pasaje juntos

[Real] 26/12/2026, en la sesión, sin Kaggle ni minutos de GitHub, 0 €. Modelo abierto Qwen3-Reranker 0.6B (`ai/qwen3-reranker:0.6B` de Docker Hub) servido por `llama-server --reranking` en la propia máquina. 30 preguntas nuevas (`orchestrator/knowledge_battery_4.json`, un taller inventado), guardadas en git antes de ejecutar el modelo. Misma regla: hacían falta 14 aciertos sin respuestas falsas.

| Confirmación, 30 preguntas | Aciertos | Con respuesta, encontradas | Respuestas falsas |
|---|---:|---:|---:|
| Palabras (la actual) | 10 | 0 de 16 | 0 de 9 |
| Modelo | 11 | 1 de 16 | 0 de 9 |
| Palabras y después modelo | 11 | 1 de 16 | 0 de 9 |

**Decisión: no se adopta.**

**Lo que sí se aprendió** (mirado después, no sirve para decidir): sin umbral, el modelo pone primero el pasaje correcto en 16 de las 21 preguntas que tienen respuesta, y entre los tres primeros en 19. En esta batería ninguna pregunta sin respuesta pasó de 0,012. El fallo está en el umbral: la batería de ajuste obliga a ponerlo en 0,949 y con eso casi siempre calla. Siguiente intento: ver qué preguntas de ajuste fuerzan ese umbral, fijar otra regla para elegirlo y confirmarla con preguntas nuevas. La batería 4 ya está usada.

Adoptarlo exigiría tener un modelo de 1,2 GB en marcha; con palabras no hace falta nada.

    python3 -m orchestrator.knowledge_rerank --url http://127.0.0.1:8091   # cuarto intento (el tercero está en el historial)

## Cuarto intento: otra regla para elegir cuándo callar. Tampoco se adopta

[Real] 26/12/2026, en la sesión, 0 €. Mismo modelo. La regla, guardada en git antes de escribir las preguntas que deciden: el umbral es el que más acierta en las baterías ya usadas (1, 2 y 4), restando un punto más por cada respuesta falsa. El listón para adoptar no cambia. Preguntas nuevas: `orchestrator/knowledge_battery_5.json` (una escuela de cocina inventada).

| Confirmación, 30 preguntas | Aciertos | Respuestas falsas | Umbral |
|---|---:|---:|---:|
| Palabras (la actual) | 10 | 0 de 9 | |
| Modelo | 16 | 3 de 9 | 0,014 |
| Palabras y después modelo | 11 | 0 de 9 | 0,929 |

**Decisión: no se adopta.** El modelo acierta más, pero contesta cuando no debe. Un mismo umbral no sirve para negocios distintos: lo que separa bien en una batería no separa en otra.

Van dos rondas sobre el umbral, así que se para. Si se retoma, hace falta otro enfoque, no otro número (por ejemplo, que un modelo que razone diga si el pasaje responde a la pregunta).

## Quinto intento, con otro método: en dos pasos. Se adopta

[Real] 26/12/2026, en la sesión, sin Kaggle ni minutos de GitHub, 0 €. El reranker elige los 5 pasajes más cercanos y un modelo pequeño (Qwen3 4B) los lee y dice cuáles responden, o ninguno. No hay umbral. El listón se guardó en git antes de escribir las preguntas: al menos 24 de 30, como mucho 1 respuesta inventada y 4 aciertos más que las palabras.

Con baterías ya usadas, a la primera: 24, 25 y 25 de 30, sin inventar nada. Las instrucciones no se retocaron después.

| Confirmación, 30 preguntas nuevas (`knowledge_battery_6.json`) | Aciertos | Respuestas falsas |
|---|---:|---:|
| Palabras | 10 | 0 de 9 |
| En dos pasos | **27** | **0 de 9** |

Falla: no vio las dos contradicciones (devuelve solo uno de los dos párrafos) y calló en una pregunta con respuesta.

Límites de la primera medida: documentos inventados y cortos (unos 20 pasajes), preguntas escritas por la misma sesión que hizo el buscador y no se ha probado con documentos grandes. Cada pregunta tarda unos 15 segundos en esta máquina, sin tarjeta gráfica.

## Con documentos grandes (26/12/2026, guías de DVS)

27 guías, 672 pasajes. Leer todos con el primer modelo era demasiado lento, así que a partir de 30 pasajes las palabras eligen los 30 candidatos. Listón escrito antes de medir, con 20 preguntas nuevas (15 con respuesta y 5 sin ella): al menos 14 bien, como mucho 1 inventada y 4 más que buscando por palabras.

| Forma | Bien | Inventadas |
|---|---:|---:|
| Palabras | 6 de 20 | 0 |
| Dos pasos con preselección | **15 de 20** | 0 |

En contra: pasa por uno. Tres de los quince aciertos son un párrafo distinto del previsto que también contesta, a juicio de la misma sesión; contando solo el previsto serían 12. Calla o falla en una de cada tres preguntas con respuesta. Tarda unos 35 segundos por pregunta. Otro modelo, viendo solo pregunta y párrafo, dio por buenos esos tres; de otros tres que se habían dado por malos también aceptó uno que no contesta, así que tiende algo al sí. Las preguntas y las respuestas obtenidas se guardan fuera del repositorio.

### Cómo se usa

```bash
python3 -m orchestrator.local_models CARPETA                              # descarga una vez (3,7 GB) y arranca
python3 -m orchestrator.knowledge_judge "pregunta" CARPETA_CON_MD         # responde con pasajes, o ninguno
python3 -m orchestrator.local_models CARPETA --stop
```

Sin los modelos en marcha, `knowledge_judge` busca por palabras y lo dice en `method`. Lo usa la sesión que necesite buscar en documentos de un proyecto o en las guías.
