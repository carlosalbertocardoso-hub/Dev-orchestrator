# Kaggle Benchmarks: diseño de la integración

Estado: **diseñado, sin ejecutar ninguna evaluación**. Nada aquí consume cuota.

## Condición previa (decisión del propietario)

Los [términos de Kaggle](https://www.kaggle.com/terms) limitan el servicio a uso interno, personal y no comercial, y la [política de uso](https://www.kaggle.com/aup) prohíbe usos ajenos a ML y ciencia de datos. No se han encontrado condiciones específicas de Benchmarks. Evaluar prompts para negocios puede quedar fuera: el propietario debe leer los términos y decidir. Si la respuesta es no, la misma batería se ejecuta con las suscripciones ya pagadas.

## Verificado el 2026-12-23 ([run 51274266213](https://github.com/carlosalbertocardoso-hub/Dev-orchestrator/actions/runs/51274266213))

- Cuota: 10 USD diarios y 100 USD mensuales, sin uso. Es distinta de la de GPU/TPU.
- 41 modelos listados (`kaggle benchmarks tasks models`), entre ellos Claude, GPT, Gemini, Gemma, Grok, Kimi y gpt-oss.
- Credencial: el secreto `KAGGLE_API_TOKEN` y la CLI 2.2.5 ya instalados.

## Mecanismo ([CLI](https://github.com/Kaggle/kaggle-cli/blob/main/docs/benchmarks.md), [librería](https://github.com/Kaggle/kaggle-benchmarks)) — documentado, no probado

```bash
kaggle b t push TAREA -f tarea.py --wait     # tarea @kbench.task; los datos van con -d
kaggle b t run TAREA -m MODELO --wait
kaggle b t status TAREA
kaggle b t download TAREA -o results         # --trajectories añade runs.json con puntuaciones
kaggle b quota --format json                 # antes y después: única medida de coste documentada
```

Las tareas parecen privadas salvo `publish`, que no se puede deshacer: **no publicar**. La integración sería un workflow manual, sin disparadores automáticos, que lea la cuota, suba la tarea, ejecute la lista cerrada de modelos, descargue como artefacto y vuelva a leer la cuota.

## Primera evaluación: revisor de cumplimiento de textos publicitarios

**Objetivo:** elegir el modelo y prompt más baratos que detecten textos de iBufetes que incumplen sus reglas deontológicas (art. 20 del Estatuto de la Abogacía, resumido en su `AGENTS.md`): promesas de resultado, cifras o testimonios inventados, captación de víctimas, integraciones no verificadas. Después, la misma estructura para publicidad sanitaria en iClínicas.

- **Datos:** 60 textos sintéticos en español, mitad conformes, etiquetados y revisados por una persona. Ningún dato de clientes.
- **Modelos:** `gemini-3.5-flash-lite`, `claude-haiku-5-5`, `gpt-6-luna`, `gemma-4-31b-it` y, como referencia, `claude-sonnet-5-5-default`.
- **Estrategias:** reglas solas, y reglas con cuatro ejemplos. Salida estructurada `{cumple, regla}`.
- **Métricas:** sensibilidad a incumplimientos (principal), falsos positivos, respuestas con formato válido, regla correcta y coste por 100 textos.
- **Aceptación:** sensibilidad ≥ 95 % con ≤ 15 % de falsos positivos; gana la opción más barata que lo cumpla.
- **Presupuesto:** primero 10 textos en un modelo para medir coste; detener si el gasto diario pasa de 2 USD. Limitar los tokens de salida: según informes de terceros, el proxy reserva el peor coste de cada llamada antes de ejecutarla.

**Sin comprobar:** precios por modelo, campos de tokens en los resultados y cómo limitar la salida desde la librería.
