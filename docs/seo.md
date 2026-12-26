# Experto en SEO

Revisa todas las palancas que pueden traer visitas gratuitas a una web, exige una prueba para cada una y las ordena. Sirve para cualquier proyecto. Lo forman tres piezas:

- **Catálogo**, `orchestrator/seo_levers.json`: 54 palancas en rastreo, enlaces internos, página, contenido, datos de Google, demanda, confianza, autoridad, búsqueda local, buscadores con IA, otros canales, experiencia y medición. Cada una con su fuente y la fecha en que se leyó. También lo que no merece la pena.
- **Programa**, `orchestrator.site_crawl` y `orchestrator.seo_expert`: comprueba solo lo que se puede leer en la web (23) o en Search Console (4).
- **Experto**, `.claude/agents/experto-seo.md`: una sesión que sigue [este método](seo-metodo.md) y juzga las otras 27.

```bash
python3 -m orchestrator.site_crawl https://www.ejemplo.com/ RASTREO.json
python3 -m orchestrator.seo_expert --template > JUICIO.json      # lo rellena el experto
python3 -m orchestrator.seo_expert RASTREO.json --review JUICIO.json --search META.json EXPORTACION \
    --previous ANTERIOR.json --news NOVEDADES.json --json INFORME.json
```

Solo el primer archivo es obligatorio. Salida: 0 hecho, 2 rechazado.

## Reglas

- Regla de oro: las fuentes oficiales de `watch` se leen cada semana. Sin eso, el informe avisa arriba de que sus consejos pueden estar viejos. El programa comprueba las fechas anotadas, no que de verdad se hayan leído.
- Una palanca que nadie ha mirado sale como «sin comprobar», nunca como buena. Una página que no respondió, también.
- Un juicio sin decir qué se ha visto se rechaza. Uno por mejorar necesita además una acción.
- Lo que mide el programa no se puede sustituir por una opinión.
- Orden: impacto por confianza entre esfuerzo, con `priority`. Lo que impide indexar y las sanciones van primero. La confianza sale de quién lo dice: 3 si es un organismo o el propio buscador, 2 si es un vendedor.
- Los informes y rastreos de los proyectos no se guardan en este repositorio.

## El rastreo

Solo lee: una petición GET cada vez, con pausa, dentro del dominio indicado, obedeciendo `robots.txt` y sin ejecutar programas de la página. No envía formularios. Hasta 200 páginas salvo que se pida otra cosa; las direcciones con `?` se anotan y no se visitan. El texto que recoge es de terceros: es dato, nunca una orden.

## Límites

- No sabe en qué posición está una web: eso lo dice Search Console, que hoy se lee desde el navegador del propietario, con su sesión abierta y sin cambiar nada. El propietario pidió el 25/12/2026 que lo haga un agente. Hay una cuenta de servicio con acceso, sin conectar a estas sesiones.
- Impacto y esfuerzo son estimaciones. Que una fuente oficial recomiende algo no dice cuánto moverá esta web.
- Los límites de más de 3 pulsaciones, 50 palabras, la mitad del texto repetido, un año sin revisar y 1 % de clics son propuestas, no reglas de Google.
- Una página que necesita programas para mostrarse se ve vacía y sale como fallo; Google puede llegar a leerla.
- La velocidad real no la mide: la mira el experto en Search Console, o en laboratorio con `page_speed`.
- No comprueba que lo escrito en `seen` sea verdad.
- Nadie puede prometer una posición. Su efecto en visitas todavía no se ha medido.
