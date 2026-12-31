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

Una causa corregida se apunta en `treated` de `improvements.json` con su fecha. Desde ese día `improve` cuenta si vuelve: dos veces, el arreglo no bastó y se propone otro; diez encargos sin repetirse, aguanta. Lo que Claude rechaza por falta de cuota no cuenta como bien ni como mal: nadie lo intentó.

## Repetir un encargo solo para medir

[Real] Activo desde el 25/12/2026. Primera prueba: cuatro encargos, dos contradictorios y dos correctos, y los cuatro como se esperaba, sin PR ni corrección. Las contradicciones eran evidentes y hubo una ejecución por caso: demuestra que funciona, no que convenga dejarlo siempre encendido.

```bash
python3 -m orchestrator.repeats make ENCARGO.json --case NOMBRE --variant antes --times 3 --out CARPETA
python3 -m orchestrator.repeats make ENCARGO.json --case NOMBRE --variant despues --times 3 --out CARPETA --spec CAMBIOS.json
python3 .github/pilot/coordinator.py enqueue CARPETA/m-....json     # uno a uno
python3 -m orchestrator.repeats compare antes despues               # lo que pide improve result
```

- Un encargo `m-…` lleva el campo `measure`. Deja su recibo y nada más: ni PR, ni corrección, ni fallo del día por una mala respuesta. Va detrás de los encargos reales y no cuenta en `improve`.
- Un fallo de cuota, entorno o aislamiento sí para la cola, como siempre. También una sesión cortada por el límite de turnos.
- Una variante solo cambia la redacción y los turnos. Las pruebas, los límites y el código de partida son los mismos, o `compare` lo rechaza. El nombre no le dice al agente qué variante es.
- `compare` da la huella de los casos antes de ejecutar nada, para escribirla en el plan. Sin todas las respuestas no da resultado.
- Primero, comparar una variante con una copia idéntica: esa diferencia es la suerte.
- Cada ejecución gasta cuota de Claude y al menos siete trabajos de GitHub, que se cobran al minuto. Máximo 10 por serie.

**«Este encargo se contradice».** Con `may_object: true` (`--may-object`), el agente puede responder eso en vez de elegir un lado. El encargo se para con causa `contradictory`, sin corrección automática, y su explicación queda en el recibo para quien lo reescriba; ningún programa la interpreta. Apagado por defecto: antes hay que medir, con encargos contradictorios a propósito (`--expect contradiction`) y con encargos correctos, que acierta y que no lo usa como excusa. Negarse en un encargo correcto cuenta como daño.

## Ejercicios difíciles, varios por ejecución

[Real] La ejecución de ejercicios está en uso desde el 25/12/2026, con `CONTROL_SHA` 9fb024e. La batería actual también se ejecutó ese día, una vez.

```bash
python3 -m orchestrator.drills check                              # cada ejercicio falla como está anotado
python3 -m orchestrator.drills make --variant actual --out CARPETA
python3 -m orchestrator.repeats compare actual cambio             # incluye qué empeora y qué mejora
```

`drill_battery.json` tiene 18 ejercicios en 4 tandas. En cada uno hay que reconstruir un módulo entero: se quitan los cuerpos de todas sus funciones y quedan nombres, constantes, documentación y comentarios de fuera. El agente ve las pruebas del módulo, las demás pruebas que fallan sin él y los módulos que importa, para que nada haya que adivinarlo. [Real] Una pasada el 25/12/2026 (variante `actual-2`, control `b6bf6ce6`): 16 de 18. Fallaron `seo`, por un carácter invisible, y `ml_forecast`. También pasa del 80 %: no sirve para comparar variantes.

- El código de partida es un commit de `main`. Los errores van en el encargo y solo existen en las copias de la ejecución.
- Cada ejercicio se juzga por separado, con todas las pruebas de `tests/orchestrator`. Una respuesta mala no arrastra a las demás.
- Los de una tanda comparten sesión: no son del todo independientes. Las dos variantes llevan las mismas tandas.
- Solo se admiten en encargos que miden. No abren PR.
- Los eligió y comprobó una sesión de Claude. Si el agente acierta más del 80 % o menos del 40 %, hay que cambiarlos antes de comparar nada.
- [Real] Primera batería, 25/12/2026 (20 ejercicios más sencillos, ya sustituidos): 18 de 20 (5 de 6 con un error, 6 de 7 con cuatro, 7 de 7 reconstruidos). Demasiado fáciles: **no servían para comparar**. Los dos fallos (`one-portfolio` y `several-cashflow`) cambian una constante (14 días, 4 decimales) cuyo valor correcto no se ve en lo que recibe el agente. Es probable que midan adivinar, no programar; el recibo no guardaba la respuesta y no se puede confirmar.
- [Pruebas] El recibo guarda la respuesta de cada ejercicio fallado. Es texto del modelo: sirve para leerlo una persona o una sesión, y ningún programa lo interpreta.
- Gasto estimado de una pasada: unos 28 minutos de GitHub (siete trabajos por tanda).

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

Candidatos siguientes, sin decidir: comparar instrucciones repitiendo las mismas tareas difíciles, probar la respuesta «este encargo se contradice» y medir el código duplicado. Al probar instrucciones, también se prueba a quitarlas.

## Primer cambio: `hidden-cases-1`

El agente ve los criterios de un encargo, pero no los casos externos con los que se le examina. Si un caso exige algo que los criterios no dicen, falla sin culpa y gasta una corrección. `python3 -m orchestrator.hidden_cases ENCARGO.json` señala esos casos antes de encolar. El criterio debe nombrar la regla, no copiar el caso: publicado, dejaría de ser una prueba independiente.

| Casos de prueba (19) | Sin el aviso | Con el aviso |
|---|---:|---:|
| Encargos defectuosos detectados, de 13 | 0 | 6 |
| Avisos falsos en encargos correctos, de 6 | 0 | 0 |

Ha pasado su regla (al menos 5 más y ningún aviso falso). El propietario aprobó conectarlo el 24/12/2026: `prepare` lo muestra en `advice` y no bloquea nada. El ciclo vigila los siguientes 10 encargos reales. Para quitarlo, se revierte su PR y se anota con `rollback`.

**Qué no demuestra.** Los 13 defectos se crearon a mano quitando una frase a encargos reales, y los escribió la misma sesión que hizo la comprobación, aunque antes de hacerla. El único que falló de verdad se hizo para fallar. Compara palabras y no significado: no ve una fecha imposible, y se le escapan 7 de 13.
