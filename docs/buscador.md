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

## Comparación con la búsqueda por significado: preparada, sin lanzar

```bash
python3 kaggle/run_search.py --dry-run     # prepara el cuaderno; no usa Kaggle
```

El cuaderno, privado, en CPU y sin Internet, solo convierte los textos inventados en vectores con un modelo abierto (E5 multilingüe, licencia MIT) que adjunta Kaggle. La decisión se toma aquí, con `orchestrator/knowledge_semantic.py`:

- El umbral se ajusta con la batería de la tienda y se confirma con la de la escuela.
- Se comparan dos opciones: solo significado, y palabras primero con significado cuando aquellas callan.
- **Regla escrita antes de ver ningún vector:** se adopta solo si acierta al menos 4 preguntas más de las 30 y no da más respuestas falsas que la búsqueda por palabras.

[Pruebas] El cuaderno funcionó de principio a fin en local con las bibliotecas reales y un modelo diminuto sin entrenar, que fue rechazado como debía. [Pendiente] No se ha comprobado que el modelo se pueda adjuntar con esta cuenta ni la versión de las bibliotecas de Kaggle. Carlos autorizó el 24/12/2026 un solo lanzamiento, con la opción `search-001` de `kaggle-experiment.yml`. Adoptarlo después sería otro trabajo: hoy el proyecto no tiene dónde ejecutar ese modelo.
