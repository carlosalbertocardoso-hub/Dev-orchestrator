# Protocolo de evaluación — Dev-orchestrator

## Objetivo
Maximizar calidad y productividad por euro, aprovechando suscripciones existentes (ChatGPT/Codex, Claude Code, Gemini) y recursos disponibles como Kaggle. No contratar servicios adicionales sin justificar su ventaja. Gemini queda pendiente de integración por decisión del usuario.

## Fases y criterios
1. **Transporte GitHub → Kaggle → GitHub**: autenticación, creación de notebook privado, estado, resultado y recuperación del JSON. Aceptación: resultado válido y GPU detectada. Separar latencia de cola de tiempo efectivo de cómputo. La prueba inicial es sintética, sin datos de clientes.
2. **GPU**: identificar modelo, VRAM, RAM, throughput y exactitud del benchmark existente. Registrar cuota antes/después cuando esté disponible. Repetir en condiciones comparables si hay variabilidad importante. No interpretar la pequeña prueba de dígitos como benchmark de LLM.
3. **Modelo abierto**: seleccionar un modelo con licencia adecuada que quepa en la VRAM observada. Evaluar en un conjunto fijo de tareas de programación/razonamiento no sensibles. Registrar calidad, latencia de inferencia, tokens/s, memoria y tiempo de carga. Descargar únicamente modelos permitidos y sin exponer credenciales.
4. **Agentes premium**: verificar compatibilidad de autenticación, cuotas reales y condiciones de Claude Code y Codex. Usar suscripciones existentes cuando el método esté autorizado. No asumir que una suscripción de chat incluye API.
5. **Delegación**: una tarea pequeña en un repositorio de ensayo, rama aislada, pruebas automáticas, resultado en PR y revisión humana antes de integrar. Comparar un agente frente a revisión cruzada; evitar agentes redundantes.
6. **Recursos alternativos**: comparar Colab, Modal y otros proveedores por cuotas efectivas, latencia, capacidad, disponibilidad, privacidad, términos y coste incremental; no integrar por defecto si no aportan ventaja demostrada.

## Registro común por ejecución
- ID, proveedor, agente/modelo y versión; tipo de tarea, versión del benchmark.
- Estado, inicio/fin, tiempo de cola, tiempo de cómputo, tiempo total.
- Recursos asignados, tokens cuando se puedan medir, cuota antes/después, coste incremental en euros cuando verificable.
- Calidad: pruebas superadas/total, exactitud de referencia cuando aplique, regresiones y revisión.
- Fallo clasificado, evidencia y necesidad de intervención manual.
- Valores no observados: null; nunca estimarlos como si fueran medidos.

## Decisión de enrutamiento
Excluir opciones que incumplan calidad, seguridad o condiciones de uso. Entre las restantes, priorizar menor coste incremental y menor tiempo total según las exigencias de la tarea. Si dos opciones tienen prestaciones similares, preferir la de menor complejidad operativa. No lanzar duplicados sin motivo. Un fallo de cola no demuestra fallo de autenticación.

## Estado inicial
La ejecución GPU número 4 (GitHub run 51050905159) fue localizada en Kaggle en estado QUEUED en el diagnóstico independiente 51052508005. Autenticación y consulta de cuotas confirmadas por ese diagnóstico; benchmark, concurrencia, integración de agentes y capacidad real pendientes. No se han modificado los repositorios de negocio.
