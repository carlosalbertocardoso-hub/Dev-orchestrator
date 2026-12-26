# Controles de calidad (fase P1)

Regla común: cada comprobación da `pass`, `fail` o `unknown`; lo que no se pudo comprobar nunca cuenta como correcto. El veredicto lo calcula `quality_gate`.

## Veredicto de una PR

```bash
python3 -m orchestrator.pr_quality 54                  # solo lee
python3 -m orchestrator.pr_quality 54 --markdown       # solo lee, en texto para una persona
python3 -m orchestrator.pr_quality 54 --publish        # lo escribe en un único comentario de la PR
python3 -m orchestrator.pr_quality 54 --diff-read SHA  # anota que se leyó ese diff y publica
python3 -m orchestrator.pr_quality 54 --diff-read SHA --covers all --extra "función que nadie pidió"  # en ramas orch/
```

Salida: 0 correcto, 1 falla, 3 falta algo, 2 rechazado. No fusiona.

**Automático en cada PR.** El trabajo `verdict` de `tests.yml` lo ejecuta tras las pruebas, con el código de `main` y permisos solo de lectura. El resultado queda en el resumen de la ejecución (pestaña Checks) y en un aviso. Informa, no bloquea: solo sale en rojo si no pudo dar el veredicto. Lo normal es «sin comprobar» hasta que alguien lea el diff y lo anote con `--diff-read`; esa anotación no repite el trabajo.

| Comprobación | De dónde sale | Obligatoria |
|---|---|---|
| `code.tests` | Trabajo `unit` de CI en el commit exacto | Sí |
| `code.secrets` | Líneas añadidas, con `redaction` | Sí |
| `code.diff_read` | Anotación del propietario o de Claude con su cuenta, ligada al commit | Sí |
| `code.receipt` | Recibo de la cola: encargo, digest y archivos idénticos | En ramas `orch/` |
| `code.request` | Quien leyó el diff, criterio por criterio, ligado al commit | En ramas `orch/` |
| `code.new_tests_fail_without_change` | El mismo recibo | En ramas `orch/`; en las demás, aviso |
| `code.review` | Codex, terminado en ese commit | Salvo encargos de riesgo bajo |
| `code.up_to_date` | Comparación con `main` | Aviso |

`merge` es aparte: aplica el permiso del propietario del 24/12/2026. `ready` exige CI, secretos, diff leído, recibo si lo hay, ningún hallazgo abierto y que no haya conflictos. La falta de Codex se declara, no se oculta. `needs_owner` lista los archivos que sigue decidiendo él (permisos, seguridad, workflows, reglas, ejecutor, este mismo control, los límites del bucle de corrección, el código que usa la clave de Kaggle y las pruebas quitadas o que pasan a poder omitirse) y `breaks_queue`, los encargos pendientes que el cambio invalidaría.

**Comparar con el encargo.** En ramas `orch/`, quien lee el diff dice qué criterios cumple: `--covers all`, `none` o sus números (`1,2,5`). Lo que falta bloquea la fusión y sale en el comentario. Lo que sobra (`--extra`, repetible) se muestra y no bloquea: retocarlo rompería la igualdad con lo verificado. Sin anotarlo queda «sin comprobar». Es el juicio de quien lee, no una prueba.

**Límites.** Una prueba que se cambia de nombre cuenta como quitada; una comprobación debilitada dentro de una prueba no se detecta: eso lo ve quien lee el diff. Que el diff se haya leído es una declaración, no una prueba. La búsqueda de secretos reconoce formas habituales, no todas. Si `main` avanza después de la CI, esta no se repite sola.

## Accesibilidad de una página local

```bash
python3 -m orchestrator.accessibility CARPETA [--page index.html]
```

Abre la página en Chrome sin ventana, como móvil (360 px) y como escritorio (1280 px), y pregunta al propio navegador. No instala nada: usa el Chrome que ya haya. Sin Chrome, todo queda `unknown`. Solo admite carpetas locales; cualquier otra dirección va a un proxy inexistente. Salida 0 con los resultados, 2 si rechaza la carpeta.

| Comprobación | Falla cuando |
|---|---|
| `a11y.lang`, `a11y.title` | Falta el idioma o el título, tras ejecutar los scripts |
| `a11y.images` | Una imagen no decorativa no tiene texto alternativo |
| `a11y.labels` | Un campo no tiene etiqueta; el texto de ejemplo no cuenta |
| `a11y.names` | Un botón o enlace no tiene nombre |
| `a11y.contrast` | Menos de 4,5:1, o 3:1 en texto grande |
| `a11y.focus` | Con el tabulador no se llega a un control, no se ve el foco o queda atrapado |
| `ux.mobile_overflow` | La página es más ancha que la pantalla del móvil |

Queda `unknown` lo que no se puede asegurar: texto sobre imágenes o degradados, transparencias, texto generado con CSS, marcos, y toda la página si le falta un recurso o carga algo de fuera. Pasar **no** equivale a cumplir WCAG: que un texto alternativo sea adecuado, el orden de lectura y el uso con lector de pantalla los juzga una persona. No ve los estados que aparecen tras pulsar algo.

Los scripts de la página se ejecutan: usar páginas propias o sintéticas.

## Rendimiento de laboratorio

```bash
python3 -m orchestrator.page_speed CARPETA [--page index.html] [--max-bytes 500000] [--runs 3]
```

Carga la página varias veces como un móvil modesto (procesador cuatro veces más lento, 150 ms de espera, unos 1,6 Mb/s), siempre sin caché. El resultado incluye las condiciones y cada medición.

| Comprobación | Límite | Obligatoria |
|---|---|---|
| `perf.lcp` | El contenido principal aparece en 2,5 s o menos | Sí |
| `perf.cls` | Saltos de contenido de 0,1 o menos | Sí |
| `perf.weight` | El que se indique; sin él, `unknown` | Aviso |
| `perf.inp` | No se puede medir sin uso real: siempre `unknown` | Aviso |

Solo pasa o falla si todas las cargas coinciden; si unas cumplen y otras no, `unknown`. Los límites son los habituales y los puede cambiar el propietario. Son datos de laboratorio: no describen a los visitantes reales ni al servidor real.

## Todo junto, según el tipo de proyecto

```bash
python3 -m orchestrator.quality docs/ejemplos/calidad/objetivo.json --markdown
```

Ejecuta los controles que permita el objetivo y los juzga con su perfil. Los campos están en la cabecera de `orchestrator/quality.py`. Salida: 0 correcto, 1 falla, 3 falta algo, 2 rechazado.

| Perfil | Obligatorio |
|---|---|
| `module` | Pruebas, secretos, diff leído, revisión |
| `landing` | Lo anterior, accesibilidad, móvil, cabeceras, velocidad, indexación, canónica, formulario, privacidad de la medición y aviso de privacidad |
| `app` | Lo anterior, teclado, autenticación, copias y errores |
| `health_landing`, `health_app` | El suyo y revisión profesional del contenido |

Lo que el perfil exige y nadie ha comprobado sale como `unknown`. Aviso de privacidad, teclado, autenticación, copias, errores y revisión profesional todavía no tienen control automático: solo los puede declarar una persona, con nombre y fecha. Esa declaración no puede sustituir a un control automático. El programa no comprueba quién la escribe: un agente no debe firmar por nadie.

El informe no demuestra que la carpeta analizada sea la del commit de `code`. `html.*` mira el archivo tal como está escrito y solo avisa: idioma y título ya los juzga el navegador. El informe lleva fecha, tarea y origen (`task`, `source`).

## Una web publicada o en vista previa

```bash
node orchestrator/capture.cjs https://www.ejemplo.es CARPETA /contacto --without=www.googletagmanager.com
python3 -m orchestrator.quality CARPETA/objetivo.json --markdown
```

Copia esa página; sin ruta, todas las del mapa del sitio. Solo hace lecturas de esa web y nunca envía un formulario; usa el Playwright de la sesión. También sirve con una web en marcha en la propia máquina (`http://127.0.0.1:3000`). Una página por carpeta para accesibilidad y velocidad; el SEO necesita la web entera, y para una publicada es mejor el [experto en SEO](seo.md).

Lo que la página carga de otros servidores no se copia: la orden los lista en `outside` y la página queda en `unknown`. `--without` disculpa los programas de un servidor cuando quien lo ejecuta ha comprobado que no cambian lo que se ve, como un contador de visitas; el informe lo dice y su efecto queda sin medir. Un estilo, una letra o una imagen que falten no se disculpan nunca.

[Real] 26/12/2026, tres páginas de iclinicas.es. La primera vez, 34 de 38 comprobaciones salieron `unknown`: no se aceptaba nada de fuera, una descarga abandonada por la página se esperaba siempre y no se entendían las direcciones sin `.html`. Además, el control del teclado acusaba en falso a las páginas con menús que se abren al pasar. Corregido, y contrastado con otro navegador automático y con los colores leídos en la web.

## SEO técnico

Forma parte del informe único cuando el objetivo indica `address`, la dirección pública prevista. Lee todas las páginas de la carpeta (hasta 200) después de ejecutar sus scripts. No visita esa dirección.

| Comprobación | Falla cuando |
|---|---|
| `seo.indexable` | `noindex` o `robots.txt` ocultan una página a Google. Las de `private` deben llevar un `noindex` que Google pueda leer |
| `seo.canonical` | Falta, hay varias o apunta a otra página, a una inexistente o a una oculta |
| `seo.title`, `seo.description` | Faltan o se repiten entre páginas |
| `seo.headings` | No hay `h1` |
| `seo.links` | Un enlace interno lleva a un archivo que no existe |
| `seo.structured_data` | El JSON-LD no es válido o no dice qué describe |
| `seo.hreflang` | Los idiomas no se nombran entre sí |
| `seo.sitemap` | No es válido, incluye páginas que no se indexan u olvida alguna |
| `seo.status` | Una respuesta guardada en `responses` no es 200; sin ellas, `unknown` |

`seo.indexable` y `seo.canonical` son obligatorias en webs; las demás avisan. Un canónico que señala a otra página se marca siempre, aunque a veces sea intencionado. Pasar significa que nada lo impide, no que Google la vaya a indexar. No juzga la calidad del texto ni si los datos estructurados son ciertos.

Para una web ya publicada y para todo lo que no es técnico, usar el [experto en SEO](seo.md).

## Formulario y medición

Se activa con `form` en el objetivo: qué escribir, qué botón pulsar, qué mensaje debe aparecer y qué evento debe contarse. Usa siempre datos inventados. El envío recibe una respuesta simulada y no sale de la máquina: prueba la página, no el servicio que hay detrás. Una de las pruebas simula que el servidor falla (error 500 en un envío `POST`); no simula una conexión cortada. En el doble clic, los dos llegan antes de la respuesta.

| Comprobación | Falla cuando |
|---|---|
| `cro.form_works` | Un campo o el botón no se pueden usar, no aparece el mensaje, un doble clic lo rompe o dice que se ha recibido cuando el servidor falla |
| `cro.error_messages` | Se acepta el formulario vacío o no se explica qué falta |
| `analytics.event_once` | El evento no se cuenta una vez, también con doble clic, al abrir la página, sin envío válido o cuando el servidor falla |
| `analytics.no_personal_data` | Un valor escrito aparece en un evento, en una dirección o en datos enviados a otro servidor |
| `analytics.consent` | Antes de elegir, la página llama a otro servidor o guarda cookies o datos locales |

Solo se leen los eventos de `dataLayer`. No detecta datos personales cifrados o transformados, no decide si una cookie era necesaria y no sustituye una revisión legal.
