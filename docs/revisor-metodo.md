# Revisar un cambio de código

Para quien no lo ha escrito y empieza sin conocer su historia. Manda [AGENTS.md](../AGENTS.md). Basado en la [guía de revisión de Google](https://google.github.io/eng-practices/review/reviewer/looking-for.html), leída el 25/12/2026.

1. **Qué promete.** Leer el encargo, la cabecera del módulo y su documento. Escribir en una frase qué debe garantizar y a quién hace daño si no lo cumple.
2. **Quién lo usa.** Buscar quién lo llama y qué hace con la respuesta. Un dato que entra y nadie mira, o una respuesta que otro interpreta mal, es un fallo aunque cada parte funcione.
3. **Buscar lo que falta, no solo lo que está mal.** Para cada promesa, preguntar qué caso la rompe:
   - valores: vacío, cero, desconocido, repetido, el límite justo, el orden cambiado;
   - estados: todos los que puede devolver el otro lado;
   - varios a la vez: ¿influye uno en los demás?;
   - texto escrito por otros: ¿puede romperlo, colarse en un mensaje o saltarse una regla?;
   - controles: ¿qué cambio dañino lo pasaría?;
   - lo que se enseña a una persona: ¿es coherente y completo?
4. **Probarlo.** Ejecutar el caso con el código real, en una copia temporal. Sin reproducirlo es una sospecha, y se dice.
5. **Mirar las pruebas.** ¿Fallarían si se quita el cambio? ¿Cubren el caso encontrado?
6. **Intentar tumbar cada hallazgo** antes de entregarlo: ¿lo impide otra pieza?, ¿está documentado como límite aceptado? Si es así, se quita.

## Entregar

Ordenado por daño. Por cada fallo: archivo y línea, qué entra, qué sale, qué debería salir, cómo se reprodujo y el arreglo más pequeño. Aparte, en una línea cada una, las sospechas. Decir qué no se ha mirado. Sin gustos de estilo ni elogios; «no he encontrado fallos» es una respuesta válida.
