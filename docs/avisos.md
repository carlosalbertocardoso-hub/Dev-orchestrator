# Llamadas cuando algo falla

El propietario aprobó el 31/12/2026 que ilert (plan gratis, 100 llamadas o SMS al mes) le llame solo en dos casos. Los avisos no llevan datos personales. Coste: 0 €.

| Caso | Quién lo detecta | Cuándo llama |
|---|---|---|
| iClínicas o Proximiti caída | `vigia/worker.js`, en Cloudflare, cada 5 minutos | Tres intentos fallidos seguidos (unos 6 minutos como mucho). Una llamada por caída |
| DVS parado y sin recuperarse | El vigilante diario (`.github/workflows/watch.yml`) deja de dar señal | 56 horas sin una revisión buena, también si GitHub no lo arranca |

El plazo de DVS es largo a propósito: GitHub ha arrancado el vigilante hasta 10 horas tarde y un fallo de un día suele arreglarse solo.

## Puesta en marcha (solo el propietario: claves y publicación)

1. En ilert, *Alert sources*: crear una de tipo **API** con la política de llamada. Copiar su *Integration key*.
2. En ilert, *Heartbeat monitors*: crear uno, intervalo **56 horas**, con esa misma fuente y el texto «DVS está parado». Copiar su *Integration URL*.
3. En GitHub, *Settings → Secrets and variables → Actions*: secreto `ILERT_BEAT_URL` con esa dirección. Lanzar una vez *Vigilante* a mano: el reloj de ilert empieza con la primera señal.
4. En Cloudflare, publicar `vigia/` (`npx wrangler deploy` en esa carpeta, o pegando `worker.js` en el panel con un *Cron Trigger* `*/5 * * * *`) y añadir el secreto `ILERT_KEY`.
5. Prueba: añadir la variable `PRUEBA` = `1`, esperar la llamada y borrarla.

## Límites

- Si cae Cloudflare o ilert, no hay aviso de las webs.
- El vigía comprueba que la portada carga y dice su nombre, no que los formularios o el panel funcionen.
- Si se acaban las 100 llamadas o SMS del mes, ilert deja de llamar hasta el mes siguiente.
