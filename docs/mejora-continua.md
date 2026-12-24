# Mejora constante de DVS

El sistema se mide a sí mismo, prueba un cambio cada vez y lo conserva solo si es mejor.

```bash
python3 -m orchestrator.improve                       # cómo va cada parte y cuál es el siguiente paso
python3 -m orchestrator.improve register PLAN.json    # el plan se escribe antes de medir
python3 -m orchestrator.improve result ID COMPARACION.json
python3 -m orchestrator.improve adopt ID [--approval TEXTO]
python3 -m orchestrator.improve rollback ID --reason TEXTO
```

Mide y propone. No edita el sistema, no encola, no ejecuta y no fusiona: cada cambio entra con su propia PR y se deshace revirtiéndola. El registro está en `orchestrator/improvements.json`.

## El ciclo

1. **Medir.** Con los recibos de la cola, las PR y la batería del buscador. Un fallo provocado para una prueba se cuenta aparte.
2. **Proponer.** Una sola cosa, por reglas fijas: deshacer lo que empeora, terminar lo empezado, corregir la causa que se repite. Un fallo suelto no basta.
3. **Planificar.** El plan fija los casos, la mejora mínima y el daño máximo antes de ver resultados. Si se edita después, el registro lo rechaza.
4. **Comparar.** Los mismos casos con y sin el cambio, una sola vez.
5. **Decidir.** Se adopta, se descarta o queda **no concluyente** si la diferencia puede ser suerte (más del 5 %, prueba de signos: hacen falta 5 mejoras de 5, o 7 de 8). Lo no concluyente nunca se adopta por números.
6. **Vigilar.** Con 10 encargos reales después, se comparan los fallos que el cambio debía evitar. Dos o más y en mayor proporción que antes: propone deshacerlo.

## Límites

- Un cambio no puede tocar lo que lo mide: pruebas, baterías, registro, diagnóstico de fallos ni veredicto de calidad.
- Las piezas protegidas necesitan el sí del propietario. Anotarlo deja constancia; no demuestra quién lo dio.
- Permisos, gasto y seguridad no se cambian por aprendizaje.
- Sin datos personales ni textos de la salida del modelo.
- Los límites (10 casos, 10 encargos, dos fallos, 30 fallos para Machine Learning) son propuestas, no valores medidos.

## Medición del 24/12/2026 [Real]

| Parte | Resultado |
|---|---|
| Encargos de la cola bien a la primera | 11 de 11 (y uno hecho para fallar) |
| Fusionados sin retoques | 11 de 11 |
| Corrección tras un fallo | 1 de 1, con el fallo provocado `s-change-1` |
| Buscador | 16 de 30 preguntas, 1 respuesta falsa |
| Modelo | Uno solo en uso: no hay con qué comparar |
| Pruebas | Desconocido: nada lo mide de forma automática |

Son encargos pequeños y sencillos. **El límite es el techo:** si todo sale bien a la primera, ninguna mejora se puede notar. Hacen falta encargos más difíciles. Sin fallos reales de los que aprender, el Machine Learning no aporta nada todavía.

Candidatos siguientes, sin decidir: comparar instrucciones o modelos repitiendo las mismas tareas difíciles (exige un modo de medición en el ejecutor), que el programador pueda responder que un encargo se contradice (también toca el ejecutor) y medir el código duplicado. Al probar instrucciones, también se prueba a quitarlas.

## Primer cambio: `hidden-cases-1`

El agente ve los criterios de un encargo, pero no los casos externos con los que se le examina. Si un caso exige algo que los criterios no dicen, falla sin culpa y gasta una corrección. `python3 -m orchestrator.hidden_cases ENCARGO.json` señala esos casos antes de encolar. El criterio debe nombrar la regla, no copiar el caso: publicado, dejaría de ser una prueba independiente.

| Casos de prueba (19) | Sin el aviso | Con el aviso |
|---|---:|---:|
| Encargos defectuosos detectados, de 13 | 0 | 6 |
| Avisos falsos en encargos correctos, de 6 | 0 | 0 |

Ha pasado su regla (al menos 5 más y ningún aviso falso). El propietario aprobó conectarlo el 24/12/2026: `prepare` lo muestra en `advice` y no bloquea nada. El ciclo vigila los siguientes 10 encargos reales. Para quitarlo, se revierte su PR y se anota con `rollback`.

**Qué no demuestra.** Los 13 defectos se crearon a mano quitando una frase a encargos reales, y los escribió la misma sesión que hizo la comprobación, aunque antes de hacerla. El único que falló de verdad se hizo para fallar. Compara palabras y no significado: no ve una fecha imposible, y se le escapan 7 de 13.
