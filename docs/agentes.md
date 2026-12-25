# Agentes: cuáles hay, para qué y cómo se ganan el puesto

Un agente es una sesión de Claude con un método escrito y pocos permisos. Si la misma entrada da siempre la misma respuesta, no hace falta: se escribe un programa. `python3 -m orchestrator.agents` muestra la lista y falla si algo no cuadra. Usar uno no gasta dinero aparte, pero sí consumo de la suscripción.

## Dos grupos

| Agente | Grupo | Qué entrega | Estado el 25/12/2026 |
|---|---|---|---|
| programador ([ejecutor](d1-ejecutor.md)) | Metaorquestador | Código y pruebas de un encargo | En uso; vive en `dvs-executor`, fuera de este registro |
| [revisor-codigo](../.claude/agents/revisor-codigo.md) | Metaorquestador | Fallos reproducidos de un cambio ajeno | Examen superado por poco |
| [experto-seo](../.claude/agents/experto-seo.md) | Proyectos | Palancas de posicionamiento por orden | En uso, sin examen |
| [experto-conversion](../.claude/agents/experto-conversion.md) | Proyectos | Dónde se pierden los contactos | Examen superado |
| verificador de textos | Proyectos | Frases sin prueba y obligaciones | **Suspendido: no se instala** |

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
4. Se instala solo si encuentra más y no suma más de una falsa alarma. Empatar no basta.

| Primer examen (Sonnet, 6 fallos por agente) | Con método | Sin método | Resultado |
|---|---|---|---|
| Revisor de código | 4 y 3 | 3 y 3 | Pasa |
| Experto en conversión | 6 y 6 | 5 y 5 | Pasa |
| Verificador de textos | 3 y 4 | 5 y 4 | No pasa |

**Qué no demuestra.** Son dos pasadas: un acierto de diferencia puede ser casualidad. Quien escribió los métodos conocía la clave. En código, las carpetas eran versiones distintas del mismo proyecto; dos pasadas, una de cada grupo, vieron en una más nueva la corrección de fallos de la clave. Las falsas alarmas se comprobaron por muestreo y no apareció ninguna. Nadie independiente puntuó.

**Qué encontró de más.** Los cuatro revisores, con método o sin él, vieron un fallo que nadie conocía: el tablero daba por lista una PR con fallos abiertos de Codex. Lo que más aporta es mirar con ojos nuevos; el método suma poco. Ninguno vio dos de la clave: una prueba quitada (uno la dejó como sospecha) y un «no falta nada» con dinero desconocido.

## Permisos

- Solo los programas y herramientas que necesita. Ninguno puede lanzar otros agentes ni usar conectores.
- `tools` es obligatorio: sin esa línea, un agente hereda todas las herramientas.
- `Bash` permite escribir aunque el texto diga que no: es una norma, no una barrera. La barrera es que la sesión no tenga credenciales de producción y que el cambio pase por una PR.
- Añadir o cambiar un archivo de `.claude/agents/` exige el sí del propietario.

## Añadir otro

Primero un trabajo real que se repita y que hoy salga mal o cueste mucho. Después el método, corto; el examen; el registro en [agents.json](../orchestrator/agents.json) y la definición. Si no pasa, se guarda el resultado y no se instala. Si se cambia un método, se examina otra vez con casos nuevos.
