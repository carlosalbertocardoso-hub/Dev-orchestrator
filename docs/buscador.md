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

**Límites.** Son pocas preguntas, escritas por la misma sesión que mejora el buscador, y sobre documentos cortos. Sirven para comparar versiones, no para prometer un porcentaje con documentos reales.
