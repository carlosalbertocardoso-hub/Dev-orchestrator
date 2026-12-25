# Plan para terminar el mandato (issue #35)

Desde el 24/12/2026 el propietario encarga a Claude continuar y terminar el proyecto. Se trabaja en este orden. "Hecho" significa probado, no descrito.

| Fase | Construido y probado con datos inventados | Falta | Depende del propietario |
|---|---|---|---|
| P0 Circuito | En real: horario, encadenado, cambio de un archivo existente, 17 de 20 encargos seguidos sin errores del ejecutor (25/12) y un fallo provocado y corregido. En pruebas: relleno de la cola | Los 3 encargos restantes de 20; ver en real el [relleno de la cola](relleno-de-cola.md) y la corrección lanzada por el ejecutor | Pegar `execute.yml` si cambia el control |
| P1 Calidad | [Controles](calidad.md) de código, HTML, cabeceras, accesibilidad, velocidad de laboratorio, SEO técnico y formularios; veredicto en cada PR, que informa y no bloquea | Usarlos en una web real | Permiso para auditar una web; revisión humana |
| P2 Datos | [Contratos](datos-y-ml.md) de conectores y datos; lectura de exportaciones de Search Console | Una exportación real; hoy ningún conector es utilizable | Autorizar cada fuente |
| P3 Crecimiento | [Experimentos, dinero y regla de decisión](negocio.md); en real, el rastreo del [experto en SEO](seo.md) | Aplicarlos a un negocio; medir si el SEO propuesto trae visitas | Elegir el negocio; aprobar los límites |
| P4 Cartera | Avisos, prioridades e informe de una página | Fichas reales de los proyectos | Decidir proyectos |
| P5 Aprendizaje | Comparación, registro y vigilancia de modelos; un experimento real en Kaggle con datos inventados; [buscador](buscador.md); [radar de propuestas](radar.md) | Datos reales; `experience` no lo usa ninguna pieza; el [ciclo de mejora](mejora-continua.md) de DVS tiene un primer cambio en uso, sin efecto demostrado en encargos reales; el buscador encuentra 5 de 16 respuestas en la batería nueva | Datos reales |
| P6 Negocio | Economía unitaria y un caso simulado completo | Un caso real | Toda decisión comercial y de dinero |

El ejecutor D1 toma los encargos pequeños (hasta dos archivos), por horario o uno tras otro mientras haya cola. Lo que no quepa se hace en una rama de sesión con PR.
