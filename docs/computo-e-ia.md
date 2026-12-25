# Cómputo e IA aplicada (24/12/2026)

## Kaggle o Colab

| | Kaggle | Google Colab |
|---|---|---|
| Estado aquí | Integrado y usado en real desde Actions, GPU incluida | No integrado |
| Uso desatendido | Sí, con el token ya guardado | La [CLI oficial](https://github.com/googlecolab/google-colab-cli) ejecuta scripts en GPU desde terminal, pero pide una cuenta de Google (OAuth o ADC) |
| Agente con notebook | Vía API/CLI | El [servidor MCP](https://github.com/googlecolab/colab-mcp) exige cliente y navegador locales |
| Pendiente | Verificar teléfono e identidad para Benchmarks | Leer la FAQ y condiciones (no accesibles desde esta sesión) y confirmar si la cuenta gratuita admite la CLI |

**Aviso (25/12/2026).** Las [condiciones de Kaggle](https://www.kaggle.com/terms) limitan su uso a fines propios, personales y no comerciales, y no en beneficio de terceros. El propietario confirmó el 26/12/2026 que **DVS no es un desarrollo comercial**: es su herramienta y no se vende. Para mejorar DVS, Kaggle vale. Para el trabajo de un proyecto que vende, o de un cliente, no se lanza nada allí. Lo pequeño se entrena en la sesión, con CPU. Lo que sigue es la recomendación anterior, sujeta a este aviso.

**Recomendación:** Kaggle como cómputo por defecto. Colab aporta como segunda opción manual cuando Kaggle no tenga cuota o haga falta otra GPU: se probaría desde el ordenador del propietario, sin guardar credenciales de Google en ningún ejecutor. Nada de datos personales en ninguno de los dos.

## IA para proyectos digitales

Casi todos los asistentes útiles necesitan responder con la información del negocio y callar cuando no la tienen. Orden propuesto:

1. **Búsqueda con citas y abstención** (`orchestrator/knowledge.py`, hecho): sin modelo ni coste. Busca palabras, no significado.
2. **Batería de preguntas** con y sin respuesta para medir aciertos y abstenciones antes de cambiar nada.
3. **Búsqueda por significado** con un modelo abierto de embeddings: entrenarlo o evaluarlo en Kaggle y adoptarlo solo si mejora esa batería.
4. **Redacción de la respuesta** con un modelo, citando pasajes. Requiere decidir qué modelo y qué coste.
5. **Usos:** asistente de preguntas frecuentes, borradores de respuesta a clientes para revisar, búsqueda en documentación interna y revisión de contenidos de una web. Publicarlo o contactar con alguien lo decide el propietario.
