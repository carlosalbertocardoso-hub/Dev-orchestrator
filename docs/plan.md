# Plan para terminar el mandato (issue #35)

Desde el 24/12/2026 el propietario encarga a Claude continuar y terminar el proyecto. Se trabaja en este orden. "Hecho" significa probado, no descrito.

| Fase | Entregas pendientes | Depende del propietario |
|---|---|---|
| P0 Circuito | Probar horario y cambio de un archivo existente; 20 encargos seguidos sin errores ni arreglos a mano; usar `quality_gate` en el circuito | Fusiones; pegar `execute.yml` si cambia el control |
| P1 Calidad | Contrato de resultado; comprobaciones de HTML, cabeceras, accesibilidad y SEO técnico, con un solo comando | Rendimiento real y revisión humana |
| P2 Datos | Inventario de conectores y contratos de solo lectura | Conectar cuentas; aprobar permisos |
| P3 Crecimiento | Diagnósticos sobre datos sintéticos | Aplicarlos a un negocio |
| P4 Cartera | Registro de proyectos, prioridades y alertas | Decidir proyectos |
| P5 Aprendizaje | Un flujo ML reproducible y registro de experiencias | Datos reales |
| P6 Negocio | Economía unitaria y un caso simulado completo | Toda decisión comercial y de dinero |

El ejecutor D1 toma los encargos pequeños (uno cada dos horas, hasta dos archivos). Lo que no quepa se hace en una rama de sesión con PR.
