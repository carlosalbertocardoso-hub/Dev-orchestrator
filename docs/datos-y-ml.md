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
