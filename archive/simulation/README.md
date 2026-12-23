# Motor simulado y puente Cloud — archivo histórico

Conserva las fuentes y pruebas originales del motor y puente que no se ejecutaban en la ruta real. No contiene una nueva arquitectura ni autoriza reactivación, instalación, credenciales o despacho.

- Fuente de referencia: main `a5d2e495bc180600ba194183761f02d27347dcdc`; los blobs trasladados son idénticos a los originales. Se conservan en las rutas históricas bajo este directorio.
- Los módulos mantienen imports originales como evidencia histórica, no forman un paquete ejecutable ni se incluyen en CI. Para reproducir las pruebas de aquella versión, usar un checkout aislado del SHA de referencia, sin secretos ni red.
- Se conserva el fichero original de pruebas de model_policy; sus pruebas de selección activa permanecen en la suite vigente y solo se retiran los casos ligados al motor.
- La única dependencia activa detectada del motor era el clasificador de tamaño de contexto de prepare.py; se conserva localmente con prueba de límites. Router, planner, ledger, compilador, TaskSpec y política de modelos permanecen activos.
- La edición parcial histórica de store.py sigue comprobándose contra los commits originales de PR #31.

El circuito privilegiado sigue suspendido hasta D1; la prueba nativa de Claude (D3) está aplazada.
