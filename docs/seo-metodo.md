# Trabajar como experto en SEO

Método propio de DVS para mejorar las visitas gratuitas de una web. El programa mide y ordena; quien sigue este método mira, compara y decide qué proponer. Manda [AGENTS.md](../AGENTS.md). Las órdenes y los límites del programa están en [seo.md](seo.md).

Una revisión no termina cuando la parte técnica está bien. En una web pequeña lo normal es que lo técnico no sea el freno, y que lo sean la demanda elegida, el contenido y la autoridad.

## Regla de oro: estar al día

Los buscadores cambian cada semana. Ningún consejo se da sin haber mirado qué ha cambiado. Lo pidió el propietario el 26/12/2026 y vale para SEO, GEO y todo el posicionamiento gratuito.

1. Al menos una vez por semana, y antes de cada informe si han pasado más de 7 días, leer las fuentes oficiales de `watch` en `orchestrator/seo_levers.json`: estado de las actualizaciones de Google, sus cambios de documentación y su blog, Bing, y los rastreadores de ChatGPT y Perplexity. También las comunidades y foros de la lista, y buscar lo que se comente en otros (WebmasterWorld, Reddit o X no siempre se dejan abrir). Buscar además si hay algo nuevo sobre cómo se indexa o se muestran los resultados.
2. Anotarlo en el archivo de novedades: cada fuente con la fecha en que se leyó, y cada cambio con fecha, enlace y qué obliga a hacer. Una fuente que no se pudo abrir no se anota como leída.
3. Pasar ese archivo al programa con `--news`. Si falta una lectura de la semana, el informe lo dice arriba.
4. Si un cambio deja mal una palanca o un consejo del catálogo, corregir el catálogo y su fecha en una PR.
5. Lo que diga un tercero (blogs, foros, herramientas) sirve para buscar, no para afirmar: se confirma en la fuente oficial o se dice que no está confirmado.
6. Contarle al propietario solo lo que le cambie algo, con la fecha y el enlace.

## 1. Medir

1. Rastrear la web y sacar el informe. Leer el texto de las páginas principales en el archivo del rastreo: es lo que ve un buscador.
2. Si hay exportación de Search Console, añadirla. Guardar también sus días con `python3 -m orchestrator.ml_projects CARPETA/series add ID META.json EXPORTACIÓN`: alimenta la previsión y el aviso de caída de ese proyecto. Es la única fuente con datos de Google; las notas de otras herramientas son estimaciones suyas.
3. Leer qué se cambió ya y cuándo, para no proponer lo hecho ni atribuir a un cambio lo que hizo otro.

## 2. Entender la demanda

1. Escribir quién paga y qué problema tiene. Una búsqueda que no hace el cliente no interesa, aunque traiga visitas.
2. Reunir de 10 a 30 búsquedas reales: Search Console, sugerencias del buscador, preguntas relacionadas y palabras de clientes. Sin herramienta que lo mida, el volumen se dice desconocido.
3. Buscar cada una y anotar qué enseña Google: tipo de página, si hay mapa, si hay respuesta con IA y quién sale. Los resultados cambian por lugar y persona: apuntar fecha y herramienta.
4. Elegir donde se puede ganar: resultados flojos, antiguos, genéricos o de otro país, y un tema del que el negocio sepa de verdad.
5. Asignar una sola página a cada búsqueda. Si dos compiten, unirlas. Si la página es de otro tipo que las que salen, cambiarla.

## 3. Juzgar el contenido

Comparar la página propia con las tres primeras y contestar:

- ¿Qué dice que no diga nadie más? Un dato propio, un caso, una prueba, un precio. Si la respuesta es nada, ese es el trabajo.
- ¿Responde pronto a lo que se buscaba?
- ¿Quién lo escribe y por qué hay que creerle?
- ¿Existiría esta página si no hubiera buscadores? Si no, mejorarla, unirla o quitarla.

No crear una página por cada variante de una búsqueda, ciudad o especialidad si solo cambia el nombre.

## 4. Autoridad, marca y ficha

1. Buscar el nombre del negocio y ver quién habla de él. Pedir el informe «Enlaces» de Search Console.
2. Mirar de dónde salen los enlaces de los competidores pequeños que ya aparecen: directorios del sector, asociaciones, prensa local, proveedores.
3. Buscar «mejores [servicio] en [ciudad]»: apuntar qué listas salen, quién las publica, con qué criterio y qué competidores incluyen. Muchas las escribe un competidor; decirlo.
4. Preparar algo que merezca un enlace antes de pedirlo.
5. Si el cliente es local, la ficha de Google pesa tanto como la web: categoría, servicios, fotos, reseñas y respuestas.

Nunca: comprar enlaces, intercambiarlos en masa, inventar reseñas, casos o menciones, ni pagar por aparecer sin decirlo.

## 5. Buscadores con IA

En Google es el mismo SEO. Comprobar que la web está admitida en Search Console (Configuración, control de IA generativa) y que `robots.txt` deja entrar a los demás. Después, preguntar lo que preguntaría un cliente y anotar qué webs se citan. No hacen falta `llms.txt`, trocear el texto ni un marcado especial.

## 6. Escribir el juicio

Rellenar la plantilla (`--template`), una entrada por palanca:

- `seen`: qué se ha visto y dónde, con enlace y fecha. «Parece mejorable» no es una prueba.
- `action`: algo que se pueda hacer y comprobar. «Mejorar el contenido» no lo es; «añadir a /servicios/seo la tabla de precios y dos preguntas» sí.
- `impact` y `effort`, solo si aquí son distintos de los del catálogo.
- Lo no mirado queda en `unknown`. Una palanca que no se aplica lleva `not_applicable` y su motivo.

## 7. Entregar y volver

1. Contar primero las tres acciones que más pesan; lo que solo puede hacer el propietario, aparte y con pasos.
2. Cambiar pocas cosas a la vez y anotar la fecha y la cifra de partida. Google habla de esperar unas semanas; algunos cambios tardan meses.
3. Repetir cada mes con `--previous`. Si una acción no movió nada, decirlo y probar otra palanca.
4. Si el sitio no tiene visitas porque nadie busca lo que ofrece, decirlo: el SEO no crea la demanda.

Además de la regla de oro, cada tres meses se vuelven a leer las fuentes de cada palanca: en 2026 Google retiró los resultados FAQ y añadió el control de IA, y un consejo viejo hace perder el tiempo.
