# Negocio y cartera (fases P3, P4 y P6)

Regla común: lo desconocido es `null`, nunca cero; los mismos datos dan siempre la misma respuesta; nada usa la red, contacta, publica ni gasta. El sistema recomienda y el propietario decide.

## Experimentos

```bash
python3 -m orchestrator.experiment plan PLAN.json                # lo valida y da su huella
python3 -m orchestrator.experiment result PLAN.json RESULTADO.json
```

El plan fija antes de empezar la hipótesis, las fechas, el coste máximo, la muestra mínima y las dos tasas de corte. El resultado cita la huella del plan: si alguien cambia el criterio después, ya no encaja y se rechaza.

| Veredicto | Cuándo |
|---|---|
| `continue` | Terminado, muestra suficiente y tasa igual o superior a `continue_from` |
| `stop` | Lo mismo, con tasa inferior a `stop_below` |
| `change` | Entre las dos |
| `insufficient` | Sin terminar, con muestra corta o con un dato desconocido |

`measures` dice qué demuestra un acierto: interés, compromiso, pago o pago repetido. El resultado incluye el intervalo del 95 % para ver lo poco que asegura una muestra pequeña.

**Límite.** La huella demuestra que el plan no cambió, no cuándo se escribió: para eso hay que guardarlo en un commit antes de empezar.

## Dinero del periodo

```bash
python3 -m orchestrator.cashflow LIBRO.json
```

De los registros de uno o varios meses completos calcula lo facturado, lo cobrado, lo vencido sin cobrar, la caja y los meses que aguanta, los ingresos recurrentes (MRR), las bajas, el coste de captar un cliente (CAC), el margen y el punto de equilibrio. El formato está en la cabecera del módulo. Reutiliza `unit_economics`.

| Regla | Motivo |
|---|---|
| Contratado, facturado y cobrado van separados | Una factura pendiente no es dinero |
| Un importe desconocido deja su total en `null` | Una suma parcial parecería un total |
| El margen se calcula sobre lo cobrado | Lo prometido no paga costes |
| Las cifras `_full` incluyen las horas del propietario; sin precio por hora quedan en `null` | Las otras favorecen al negocio |
| Sin bajas todavía no hay valor de cliente (LTV) | Nadie se queda para siempre |
| Si se vende por debajo del coste, `break_even_possible` es `false` | Más clientes no lo arreglan |

**Límites.** Importes sin IVA: la caja no es el saldo del banco. Los impuestos solo cuentan si se anotan como pago. Con pocos clientes, las bajas y el LTV son orientativos: `customer_months` dice sobre cuántos meses de cliente se calculan. Las bajas cuentan a quien ya estaba al empezar el mes: quien entra y se va dentro del mismo mes no aparece.

## Regla de decisión

```bash
python3 -m orchestrator.decision HECHOS.json [--criteria CRITERIOS.json]
```

Une el experimento, el embudo y el dinero en una recomendación: `continue`, `change`, `stop` o `gather` (falta un dato, y dice cuál). Primero manda el experimento, con su criterio escrito de antemano; los números solo pueden volver la respuesta más prudente. Un buen ingreso no rescata un experimento fallido.

| Situación | Recomendación |
|---|---|
| Bloqueo legal o de seguridad, experimento fallido o ningún canal | Parar |
| Experimento sin conclusión o ingreso desconocido | Conseguir ese dato |
| Sin cobros | Cambiar el punto donde se atasca la venta |
| Solo se probó el interés y nadie ha recibido una oferta | Continuar con una prueba de pago |
| Cobra, pero gasta más de lo que cobra, cobra tarde, con poco margen, con muchas bajas o captando caro | Cambiar eso antes de crecer |
| Cobra con margen | Continuar; `may_grow` solo si no falta ningún dato y el canal funciona |

**Los límites de `decision_criteria.json` son una propuesta sin aprobar** (margen mínimo 50 %, bajas máximas 10 % al mes con 20 meses de cliente observados, LTV/CAC mínimo 3, recuperación máxima 12 meses, vencido máximo 20 %). Los fija el propietario; mientras tanto, cada respuesta lleva `criteria_status: proposed`.

## Cartera

```bash
python3 -m orchestrator.portfolio CARTERA.json
```

Revisa todos los proyectos y da avisos ordenados por urgencia, los cambios de cobros y costes desde la revisión anterior y dónde trabajar. Reutiliza `project_card` y `priority`.

| Nivel | Avisos |
|---|---|
| `now` | Caída, seguridad o gasto inesperado |
| `today` | Cobro fallido |
| `stop` | Se cumple el criterio de salida |
| `question` | 14 días sin actividad: continuar, pausar o cerrar |
| `week` | Indicador fuera de límites con muestra suficiente, o acción vencida |
| `gap` | Falta un dato; no es una alarma |

Cada aviso tiene un identificador por episodio: con los anteriores en `seen`, solo los nuevos llevan `new`. Un proyecto en pausa o congelado no genera avisos de rutina, pero sí de daños, y su trabajo queda en `held` tenga la puntuación que tenga: solo el propietario lo reactiva. Propone un proyecto principal y otro en validación, con un único paso cada uno; ese reparto y los 14 días son una propuesta sin aprobar.

## Caso completo

```bash
python3 -m orchestrator.business_case docs/ejemplos/negocio/caso.json
```

Recorre un negocio ficticio entero: evidencia y contraevidencia, experimento, embudo semanal, cobros con un impago, economía, decisión y lección. Solo admite datos sintéticos: un caso real necesita antes el permiso del propietario.

Rechaza el caso si sus piezas se contradicen: más pagos de prueba que clientes que pagaron, clientes que no cuadran con el libro, semanas que faltan o un criterio cambiado después. La lección guarda de qué plan sale y caduca a los 180 días (propuesta). Solo se recuperan las vigentes, del mismo proyecto y de la misma clase de datos. No usa `experience`, que exige el commit de un encargo de desarrollo.

## Informe de una página

```bash
python3 -m orchestrator.business_report docs/ejemplos/negocio/cartera.json --case docs/ejemplos/negocio/caso.json
```

Escribe en español lo que respondieron la cartera y los casos: qué ha cambiado, dónde trabajar, qué parar, qué decide el propietario con una recomendación, qué datos faltan y el detalle de cada caso. Si un caso recomienda parar, no propone trabajo en él; si el proyecto está en pausa o congelado, no empuja a reactivarlo. Aun así, dice si no se conoce su dinero. No decide nada por su cuenta. Las listas largas se cortan y dicen cuánto dejan fuera. Lo simulado lleva el aviso arriba.
