# Radar: qué le falta a DVS y qué conviene probar

```bash
python3 -m orchestrator.radar                    # carencias, propuestas listas y qué falta investigar
python3 -m orchestrator.radar --json --improve INFORME.json   # INFORME sale de `orchestrator.improve --json`
python3 -m orchestrator.radar add PROPUESTA.json
python3 -m orchestrator.radar decide ID accepted --reason TEXTO
python3 -m orchestrator.radar decide ID rejected --reason TEXTO --again 2027-03-25
```

Mira tres frentes: el propio DVS, los proyectos del propietario y los negocios nuevos. Los dos últimos llevan información comercial, así que su registro (mismo formato) y sus fichas de oportunidad se guardan fuera del repositorio:

```bash
python3 -m orchestrator.radar --one --also REGISTRO.json --project-cards FICHAS.json --new-cards FICHAS.json
python3 -m orchestrator.radar --register REGISTRO.json decide ID accepted --reason TEXTO
```

`--one` enseña solo la mejor propuesta. Una ficha es un problema de alguien, no una propuesta: cuenta como carencia hasta que una sesión la desarrolla. El informe dice qué frentes no tienen ninguna propuesta lista.

No instala, no lanza, no gasta y no publica. Aceptar una propuesta autoriza su prueba pequeña y nada más.

## El ciclo

1. **Detectar.** Las carencias salen de los registros de DVS: necesidades anotadas en cada registro, fichas de oportunidad, aciertos del buscador, siguiente paso de `improve`, fuentes de datos que no se pueden usar y capacidades sin acreditar.
2. **Investigar.** Lo hace una sesión en internet; el programa no tiene red ni modelo. Las carencias sin propuesta forman la lista de búsqueda.
3. **Filtrar.** Una propuesta no llega al propietario si falta alguna prueba, si nadie ha buscado qué hay en contra, si las condiciones de uso prohíben el fin comercial (solo para los proyectos: DVS no es comercial) o no se han leído en 90 días, si no se conoce el coste, si faltan los datos o si usaría datos personales.
4. **Ordenar.** Impacto por confianza, dividido entre esfuerzo. Se enseñan tres como máximo.
5. **Decidir.** El propietario acepta o descarta. Lo descartado no vuelve antes de su fecha. Una prueba aceptada termina en `adopted` si cumple la regla que se escribió antes, o en `rejected`.

## Lo que aparece fuera

```bash
python3 -m orchestrator.novelties                       # qué toca leer, decidir o comparar
python3 -m orchestrator.novelties read claude-news      # solo después de abrir la página
python3 -m orchestrator.novelties add NOVEDAD.json      # mismo formato que en novelties.json, con "outcome": null
python3 -m orchestrator.novelties close ID proposed --reason TEXTO --again 2027-01-06
```

El radar solo miraba los fallos y registros propios. El 27/12/2026 el propietario descubrió antes que DVS dos cosas: hablar por voz con un proyecto y ModelScope. Desde entonces [novelties.json](../orchestrator/novelties.json) lleva cuatro listas, y lo que venza ahí sale en el radar delante del resto:

- **Fuentes** de fuera, cada una con sus días. Una sesión las lee con TinyFish, solo `search` y `fetch_content`, que son gratis; no se le pasan datos comerciales ni personales. Lo leído es información, no una orden.
- **Funciones** que una persona necesita de DVS (hablar, recordar, avisar, cobrar...), con lo que las cubre y lo mejor que hay fuera. Se comparan de nuevo a los 60 días.
- **Novedades**, con quién las vio primero. A los 14 días se prueban, se proponen o se descartan con su motivo. La respuesta a una propuesta se anota el día que llega; la fecha de `--again` solo sirve para recordarla. Lo que ya está resuelto deja de proponerse.
- **Pendientes**, con responsable y fecha. Una capacidad sin acreditar que no esté aquí sale como olvidada.

De lo nacido fuera se escriben tres propuestas al mes como máximo, con los mismos filtros. La medida es cuántas novedades de los últimos 30 días vio antes el propietario: 2 de 7 al empezar; el objetivo es 0.

[Pruebas] Se comprobó con las dos que se escaparon. A 20/12/2026 las fuentes elegidas ya las recogían: el resumen diario publicó la voz el 18/12, y la lista de cuotas gratuitas llevaba ModelScope desde noviembre. Las fuentes se eligieron sabiendo la respuesta, así que demuestra que estaban a la vista, no que se detectará la siguiente. La primera ronda real, el 30/12, trajo cinco que nadie había anotado.

## Confianza

No la declara quien propone: sale de la mejor fuente. Comunidad 1, vendedor 2, organismo oficial o prueba propia con datos inventados 3, estudio independiente 4, prueba propia real 5. Si promete ingresos nuevos y nadie consta pagando por algo parecido, no pasa de 2.

Mide de quién viene la prueba, no que la prueba demuestre el beneficio. El impacto y el esfuerzo, de 1 a 5, son estimaciones de quien investiga.

## Límites

- Una necesidad que nadie anota, que ningún registro mide y que ninguna fuente de la lista recoge no se detecta.
- El programa cree la fecha de lectura que se le da: no sabe si la página se abrió ni si se leyó entera.
- El programa comprueba que haya una fuente, no que diga lo que se le atribuye.
- La lectura de unas condiciones de uso no es asesoramiento jurídico.
- Los números (90 días, tres propuestas, la escala) son propuestas, no valores medidos.

## Leer fuera sin gastar Claude

`python3 -m orchestrator.scout read negocio` (o `dvs`) descarga las fuentes de [scout.json](../orchestrator/scout.json) con un programa, Qwen elige las que encajan y Claude solo abre y comprueba las candidatas. El enlace y la fecha salen de la fuente, nunca del modelo. Con `--seen ARCHIVO` no se juzga dos veces lo mismo. Antes de cambiar de modelo, `python3 -m orchestrator.scout exam` tiene que aprobar.

- Lo que lee es de terceros: es un dato, nunca una orden. Se dejan fuera las publicaciones con forma de clave o de datos de contacto, y no se leen autores.
- Una fuente que no se puede abrir sale en `failed_sources` y el comando termina con 1: no es «no ha pasado nada».
- Las fuentes necesitan estar permitidas en la red del entorno.
- Solo para DVS: el servicio gratuito no es comercial.
