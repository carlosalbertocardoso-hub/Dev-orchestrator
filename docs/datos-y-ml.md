# Datos y Machine Learning (fases P2 y P5)

Regla común: lo desconocido es `null`, nunca cero; lo sintético se declara; una entrada dudosa se rechaza, no se interpreta. Sin red, sin librerías externas y sin datos personales.

## Contratos de datos

```bash
python3 -m orchestrator.data_contract connectors          # qué fuente se puede usar hoy y por qué no
python3 -m orchestrator.data_contract dataset DATOS.json  # valida un conjunto de datos
```

Salida: 0 aceptado, 2 rechazado con un código que no repite el contenido.

**Conector** (`orchestrator/connectors.json`). Solo lectura, sin datos personales, límite de coste 0 € y ligado a una entrada de `capabilities.json`. `verified` exige fecha, evidencia y una lectura descrita, y no puede ir por delante de su capacidad. Para usarse además necesita autorización, coste conocido y lectura de menos de 30 días. Hoy ninguno cumple todo: el informe dice qué falta en cada uno.

**Conjunto de datos.** Origen, superficie, proyecto, periodo, zona horaria, fecha de recogida, clase (`real`, `estimated`, `synthetic`), límites conocidos y valores. Cada métrica tiene un único nombre, unidad y definición en `METRICS`. Un periodo sin terminar no puede declararse completo. `compare` no mezcla proyectos, fuentes, clases ni periodos de distinta duración.

**Límite.** La detección de datos personales reconoce correos, teléfonos e identificadores españoles con formas habituales; no reconoce el nombre de una persona.

## Search Console desde una exportación manual

```bash
python3 -m orchestrator.search_console META.json EXPORTACION.zip [--previous META2.json ANTERIOR.zip] [--datasets]
```

Lee la carpeta o el `.zip` que descarga Search Console, en español o inglés, sin extraer nada al disco. `META.json` indica proyecto, clase, periodo y fecha de recogida. El informe da totales, cambio frente al periodo anterior y consultas entre las posiciones 8 y 20 con al menos 100 impresiones (umbrales propuestos).

- Los totales salen solo de la tabla diaria. Si falta un día, son desconocidos. Google omite las consultas poco frecuentes, así que sumar consultas daría de menos; el informe dice qué parte de los clics tiene consulta conocida.
- Comprueba el CTR contra clics e impresiones. Un formato, número o cabecera inesperado se rechaza.
- Elimina y cuenta las filas con datos de contacto; declara filtros, límite de 1000 filas y días aún provisionales.
- Los datos reales se rechazan si `gsc-export` no tiene autorización del propietario en `connectors.json`.

**Límite.** Probado con exportaciones sintéticas y, el 25/12/2026, con una exportación real en español, que obligó a admitir tres formas nuevas; no con una real en inglés. Si Google cambia o traduce de otro modo una cabecera, se rechazará.

## Contratos de Machine Learning y datos sintéticos

```bash
python3 -m orchestrator.ml_data CARPETA [--weeks 208] [--seed 42] [--shift-at 208 --shift-factor 0.6 --version 2]
python3 -m orchestrator.ml_contract dataset CARPETA/card.json CARPETA/rows.json
python3 -m orchestrator.ml_contract experiment orchestrator/experiments/demand-001.json
```

- **Datos.** Rechaza datos personales, licencia desconocida, columnas sin definición, semanas que faltan sin declararse y filas cuya huella no es la de la ficha.
- **Experimento.** Todo se fija antes de ver resultados: datos, variables, división, modelos, métrica y límites de promoción. Coste 0 € y CPU.
- **Sin fugas.** División solo por tiempo. Con previsión a cuatro semanas, una variable como `lag_3` se rechaza: ese dato aún no existiría al decidir.
- **Primer caso.** 208 semanas inventadas: 130 para entrenar, 26 para ajustar y 52 apartadas. El diseño inicial apartaba 26, por debajo del mínimo propuesto de 30 observaciones; con 52 se evalúa además un año completo. No demuestra una demanda real.

## Comparar una regla sencilla con un candidato

```bash
python3 -m orchestrator.ml_forecast orchestrator/experiments/demand-001.json CARPETA/card.json CARPETA/rows.json --out RESULTADO
```

Ajusta con validación, vuelve a entrenar sin tocar la prueba y evalúa una sola vez en las semanas apartadas. El informe da error, ganancia frente a la referencia, su rango al 90 % por bloques de semanas y el error en cuatro tramos. Mismas entradas, mismo informe. No decide qué modelo usar.

Resultado con la serie inventada (error medio, en solicitudes por semana):

| Modelo | Error | Ganancia (rango 90 %) |
|---|---:|---:|
| Misma semana del año pasado (regla sencilla) | 13,4 | — |
| Regresión lineal | 3,5 | 74 % (70–79 %) |
| Media de entrenamiento | 26,6 | −98 % |

La ganancia es grande porque la serie se inventó con una tendencia que la regla sencilla no ve; en datos reales será otra.

`predict` usa el modelo guardado, da un rango orientativo (el 80 % de los errores de validación) y, si falta un dato, recurre a la misma semana del año pasado y lo dice. Rechaza datos posteriores al momento de decidir.

## Registro de modelos: proponer, rechazar y volver atrás

```bash
python3 -m orchestrator.ml_registry REGISTRO.json register EXPERIMENTO.json card.json rows.json
python3 -m orchestrator.ml_registry REGISTRO.json promote 2 [--approval "…"]
python3 -m orchestrator.ml_registry REGISTRO.json rollback --reason "…"
python3 -m orchestrator.ml_registry REGISTRO.json show
```

El primer modelo en uso es siempre la regla sencilla. `register` repite la comparación contra el modelo en uso y guarda todos los intentos, también los malos.

| Resultado | Decisión |
|---|---|
| Gana al menos un 5 %, la ganancia no puede ser ruido y ningún tramo empeora más de un 10 % | `propose` |
| Gana poco o puede ser ruido | `keep`: sigue el actual |
| Peor que el actual, que la regla sencilla o en un tramo | `reject` |
| Menos de 30 semanas de prueba | `unknown` |

Nada se sustituye solo. `promote` comprueba antes que el modelo anterior sigue funcionando, para poder volver. Si los datos no son inventados exige la aprobación del propietario; el texto deja constancia, pero no prueba quién la dio. Se cuenta cuántas veces se ha mirado la misma prueba: muchas miradas acaban eligiendo por suerte. Los umbrales son propuestas pendientes de que las confirme el propietario.

## Vigilancia del modelo en uso

```bash
python3 -m orchestrator.ml_monitor REGISTRO.json card.json rows.json
```

Recibe una versión más larga de la misma serie y mira solo las semanas posteriores a la prueba. Avisa y propone; no cambia nada ni reentrena.

| Estado | Cuándo | Salida |
|---|---|---:|
| `normal`, `waiting` | Sin señales, o menos de 8 semanas con resultado | 0 |
| `look` | Error de 1,25 veces el registrado, o cambios anuales poco habituales | 3 |
| `degraded` | Error de 1,5 veces el registrado | 1 |
| `bad_data` | Falta más del 20 % de las semanas | 1 |

El diseño proponía avisar con 1,25. Medido con 300 series inventadas sin ningún cambio y 13 semanas, ese límite se pasa en el 21 % de los casos solo por azar; con 1,5 baja al 4 %. Una caída del 10 % se detecta como `degraded` en 298 de 300. Por eso 1,25 solo pide mirar. Con otras series los porcentajes serán distintos.

Un resultado todavía desconocido se espera: no cuenta como acierto ni como error.

## El mismo bucle para todos los proyectos

```bash
python3 -m orchestrator.ml_projects CARPETA                         # estado, sin escribir nada
python3 -m orchestrator.ml_projects CARPETA add ID DIAS.json        # {"2026-12-30": 12}
python3 -m orchestrator.ml_projects CARPETA add ID META.json EXPORTACIÓN   # Search Console
```

`CARPETA/series.json` dice qué se cuenta cada día en cada proyecto, quién lo recoge y, si aún no hay nada que contar, a qué espera. Solo recuentos: nunca datos de personas. Lo arranca `health` en el ciclo diario; nadie tiene que acordarse.

1. **Recoger.** Si los datos dejan de llegar, avisa.
2. **Entrenar.** Desde 70 días compara tres formas de prever cada día con una semana de antelación, y repite cada 28 días nuevos contra la que esté en uso.
3. **Vigilar.** Avisa si la última semana cae un 40 % o más respecto a las cuatro anteriores. Que una serie crezca no es una avería.
4. **Proponer.** Una forma mejor se propone; ponerla en uso con datos reales lo aprueba el propietario.

[Real] 31/12/2026, 91 días de apariciones de iClínicas en Google: gana la regla sencilla, copiar el mismo día de la semana anterior (error medio de 10,4 apariciones al día). La media de la última semana falla menos en conjunto (9,1), pero empeora en un tramo y la regla la rechaza; la regresión falla más (17,3). La causa es que las apariciones se multiplicaron en noviembre y diciembre.

[Pruebas] Aviso de caída, sobre esos mismos 91 días y con caídas añadidas a propósito: ningún aviso falso en 57 días; una pérdida del 80 % se ve en 39 de 41 casos, en unos seis días; una del 50 %, solo en 7 de 41, porque la serie crecía. El umbral se eligió con estos datos, así que en otros puede ir peor.

[Real] Prever qué encargo de programación fallará, con los 25 reales de la cola (3 fallos): no se puede todavía. Dejando uno fuera cada vez acierta 22 de 25, lo mismo que decir siempre «saldrá bien», y no prevé ningún fallo. `improve` avisa al llegar a 30 fallos.

Un proyecto que vende puede usar este bucle, que es código propio. Kaggle y ModelScope siguen siendo solo para DVS.

## Repetir un experimento en Kaggle

```bash
python3 kaggle/run_experiment.py demand-001 --dry-run   # prepara y ejecuta solo aquí
```

Sin `--dry-run` necesita el token de Kaggle, que solo está en GitHub Actions. Lanza un notebook privado, en CPU y sin Internet, con el mismo código y los mismos datos inventados, y comprueba que da el mismo resultado que esta máquina.

- **Lista cerrada.** Solo experimentos de `orchestrator/experiments/` y datos generados aquí. No admite código libre.
- **No repite.** El nombre del notebook sale de su contenido exacto. Si ya existe, recoge el resultado; si no está claro, no lanza nada.
- **Distingue errores.** 0 mismo resultado; 1 falló el experimento o salió distinto; 2 rechazado; 3 falló Kaggle.

**Probado en real** el 24/12/2026 con un lanzamiento ([run 51648129380](https://github.com/carlosalbertocardoso-hub/Dev-orchestrator/actions/runs/51648129380)): notebook privado en CPU, resultado idéntico al local. Recoger un notebook ya existente y los fallos de Kaggle solo se han probado con un cliente simulado. Los notebooks no se borran: son el registro que evita repetir. Para lanzar otro: Actions, «Kaggle experiment», «Run workflow».
