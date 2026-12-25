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

## Confianza

No la declara quien propone: sale de la mejor fuente. Comunidad 1, vendedor 2, organismo oficial o prueba propia con datos inventados 3, estudio independiente 4, prueba propia real 5. Si promete ingresos nuevos y nadie consta pagando por algo parecido, no pasa de 2.

Mide de quién viene la prueba, no que la prueba demuestre el beneficio. El impacto y el esfuerzo, de 1 a 5, son estimaciones de quien investiga.

## Límites

- Una necesidad que nadie anota y que ningún registro mide no se detecta.
- El programa comprueba que haya una fuente, no que diga lo que se le atribuye.
- La lectura de unas condiciones de uso no es asesoramiento jurídico.
- Los números (90 días, tres propuestas, la escala) son propuestas, no valores medidos.
