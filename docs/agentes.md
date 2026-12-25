# Agentes: cuáles hay, para qué y cómo se ganan el puesto

Un agente es una sesión de Claude con un método escrito y pocos permisos. Si la misma entrada da siempre la misma respuesta, no hace falta: se escribe un programa. `python3 -m orchestrator.agents` muestra la lista y falla si algo no cuadra. Usar uno no gasta dinero aparte, pero sí consumo de la suscripción.

## Dos grupos

| Agente | Grupo | Qué entrega | Estado el 25/12/2026 |
|---|---|---|---|
| programador ([ejecutor](d1-ejecutor.md)) | Metaorquestador | Código y pruebas de un encargo | En uso, fuera de este registro |
| revisor-codigo | Metaorquestador | Fallos reproducidos de un cambio ajeno | Con método; pasa por poco |
| preparador-encargos | Metaorquestador | Huecos y contradicciones antes de encolar | Perfil sin método |
| critico | Metaorquestador | Qué falta para cumplir el objetivo, con otro modelo | Perfil sin método |
| experto-crecimiento | Proyectos | El freno, un canal y una prueba con cifra y fecha | Perfil sin método |
| experto-seo | Proyectos | Palancas de posicionamiento por orden | En uso, sin examen |
| experto-conversion | Proyectos | Dónde se pierden los contactos | Con método; pasa |
| experto-ventas | Proyectos | Propuestas y respuestas para que las envíe el propietario | Con método; pasa |
| operaciones-cliente | Proyectos | Del «sí» al cobro, la entrega y la continuidad | Perfil sin método |
| experto-seguridad | Proyectos | Riesgos de seguridad y privacidad | Perfil sin método |
| experto-diseno | Proyectos | Problemas de uso, con capturas | Perfil sin método |
| verificador-publicacion | Proyectos | Frases sin prueba y datos legales | Perfil sin método |

**Perfil sin método:** el modelo solo ya hace bien ese trabajo y nuestras instrucciones no lo mejoraron. El agente aporta el momento de usarlo, el formato de entrega y los permisos justos, no más acierto.

## Quién propone el siguiente

El propietario no tiene que pedirlo. DVS parte del objetivo, no de lo que ya se ha hecho: [agents.json](../orchestrator/agents.json) reparte los trabajos por etapas, desde encontrar un negocio hasta conservar al cliente, y desde ver un fallo hasta repetir el ciclo. Si una etapa o un trabajo no tiene a nadie, `orchestrator.agents` lo propone y el [radar](radar.md) lo incluye. Lo que espera lleva un motivo y una fecha: ese día vuelve a salir.

La primera versión solo proponía lo que ya se había hecho dos veces a mano. Por eso no vio que faltaba crecimiento: nadie lo había hecho nunca. Lo tuvo que decir el propietario.

Las etapas las escribió una sesión. Lo que falte en ese mapa lo busca `critico` en el [ciclo](ciclo.md). DVS elige el perfil, lo escribe y lo examina sin preguntar; instalarlo sí necesita permiso.

## Cómo se pasan el trabajo

1. La sesión del hilo encarga: objetivo, material, qué debe entregar, permisos y límites. Los agentes no se llaman entre sí.
2. Cada especialista mira y propone. **Solo uno escribe** en cada tarea: el programador o la sesión.
3. El revisor empieza sin lo que piensa quien escribió. Se comprueba cada hallazgo antes de corregir; dos rondas como máximo.
4. Publicar, gastar, contactar y tocar permisos lo decide el propietario.

En paralelo solo van trabajos independientes. Repartir uno que va por pasos suele empeorarlo.

## El examen

1. Reunir fallos reales ya conocidos y guardar la clave **antes** de empezar.
2. Mismo modelo y mismo encargo, dos pasadas con el método y dos sin él, sin ver historial ni clave.
3. Contar aciertos y falsas alarmas, comprobando cada afirmación dudosa.
4. El **método** se queda solo si encuentra más y no suma más de una falsa alarma. Empatar no basta.
5. Sin método, el **perfil** se queda si el modelo solo encontró al menos la mitad de los fallos, con una falsa alarma por pasada como mucho.

La regla 5 se añadió después de ver los resultados: tres métodos empataron y uno restó, pero el trabajo hacía falta. No convierte un empate en una mejora.

| Examen (Sonnet, dos pasadas por columna) | Clave | Con método | Sin método | Resultado |
|---|---|---|---|---|
| Revisor de código | 6 | 4 y 3 | 3 y 3 | Con método |
| Experto en conversión | 6 | 6 y 6 | 5 y 5 | Con método |
| Verificador de textos | 6 | 3 y 4 | 5 y 4 | Perfil sin método |
| Experto en ventas | 10 | 9 y 9 | 7 y 7 | Con método |
| Preparador de encargos | 8 | 8 y 8 | 8 y 8 | Perfil sin método |
| Seguridad y privacidad | 5 | 3 y 3 | 3 y 3 | Perfil sin método |
| Diseño y uso | 9 | 9 y 9 | 9 y 9 | Perfil sin método |
| Crítico | 6 | 6 y 6 | 6 y 4 | Perfil sin método |
| Crecimiento | 9 | 9 y 9 | 9 y 8 | Perfil sin método |
| Operaciones con clientes | 8 | 8 y 8 | 8 y 8 | Perfil sin método |

**Qué no demuestra.** Son dos pasadas: un acierto de diferencia puede ser casualidad. En los tres primeros, quien escribió los métodos conocía la clave; en los cuatro siguientes, el método se escribió antes. Diseño y ventas usaron casos inventados por la misma persona, y encargos y diseño salieron demasiado fáciles para distinguir nada. Los cuatro de encargos pararon uno que ya se había ejecutado bien: cuenta como falsa alarma. Los cuatro de seguridad pasaron por alto dos fallos: la contraseña en la dirección si el navegador no había cargado el código, y un QR desactivado que seguía valiendo. En código, las carpetas eran versiones distintas del mismo proyecto; dos pasadas, una de cada grupo, vieron en una más nueva la corrección de fallos de la clave. Las falsas alarmas se comprobaron por muestreo y no apareció ninguna. Lo examinado fue el modelo solo: las definiciones cortas de los perfiles sin método se escribieron después, con lo aprendido, y no se han examinado. En los tres últimos (crítico, crecimiento y operaciones) sí se examinó la definición corta, con casos de una página; la del crítico se escribió conociendo la clave. La ventaja de crecimiento es de un acierto y no se cuenta como mejora. Nadie independiente puntuó.

**Qué encontró de más.** Los cuatro revisores de código, con método o sin él, vieron un fallo que nadie conocía: el tablero daba por lista una PR con fallos abiertos de Codex. Lo que más aporta es mirar con ojos nuevos; el método suma poco. Dos de la clave no los confirmó nadie: una prueba quitada (uno la dejó como sospecha) y un «no falta nada» con dinero desconocido.

## Permisos

- Solo los programas y herramientas que necesita. Ninguno puede lanzar otros agentes ni usar conectores.
- `tools` es obligatorio: sin esa línea, un agente hereda todas las herramientas.
- `Bash` permite escribir aunque el texto diga que no: es una norma, no una barrera. La barrera es que la sesión no tenga credenciales de producción y que el cambio pase por una PR.
- Añadir o cambiar un archivo de `.claude/agents/` exige el sí del propietario.

## Añadir otro

Primero, una etapa o un trabajo sin nadie, o que hoy salga mal. Después, el examen, el registro en [agents.json](../orchestrator/agents.json) y la definición, de 30 líneas como máximo. Si no pasa, se guarda el resultado y no se instala. Si se cambia un método, se examina otra vez con casos nuevos.
