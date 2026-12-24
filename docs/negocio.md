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
