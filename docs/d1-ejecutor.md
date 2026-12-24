# D1 — diseño del ejecutor privado (no implementado)

Fecha: 2026-12-24. Base: 71631c95f2a0a8906901c4027e2b387ed7dcdb23. Solo diseño; no autoriza crear infraestructura ni reactivar dispatch. La ruta histórica de [dispatch](dispatch.md) queda suspendida. Reutilizar TaskSpec, manifest, preflight, ledger, dispatcher, verificador y materialize; no construir otro motor.

## Frontera de confianza

Repositorio de coordinación actual: agentes con acceso de trabajo limitado a ramas y PR autorizadas. Ningún secreto de ejecución ni permiso sobre el futuro repositorio privado del ejecutor. Un repo separado, propiedad exclusiva del propietario, contendría únicamente workflow y código de control revisado, fijado por SHA. No instalar allí conectores ChatGPT/Codex/Claude Cloud ni conceder acceso a sus identidades; revisar también accesos heredados, colaboradores, equipos, Apps y tokens de usuario. Si el conector actúa con identidad del propietario y no puede limitarse, D1 queda bloqueado: la privacidad del repo por sí sola no basta.

| Identidad | Permisos previstos |
|---|---|
| Propietario humano | Administrar ejecutor, aprobar digest, iniciar manualmente, revisar resultados y revocar; nunca compartir credenciales con agentes |
| Coordinador | Leer manifest y evidencia sanitizada en repo actual; publicar draft autorizada; sin acceso al ejecutor |
| Identidad de lectura del ejecutor | Token temporal limitado a Contents read y Metadata del único repo destino autorizado; sin escritura ni otros repos |
| Trabajo de generación | OAuth de Claude solo en paso de generación confiable; sin token GitHub, herramientas de shell/red arbitrarias, MCP ni acceso a archivos secretos; modelo recibe solo contexto autorizado |
| Verificador | Runner separado, sin secretos ni token útil; código generado aislado, sin red, sin privilegios, límites de recursos |
| Revisor Codex | Solo diff publicado y SHA exacto del repo destino; no ejecutor ni credenciales |

No ejecutar código generado en el proceso privilegiado. La credencial OAuth es necesaria para el cliente confiable de Claude, no para el modelo ni sus herramientas. Si no se acredita separación efectiva del cliente y sus herramientas, no habilitar generación. No pasar secretos por argumentos, prompts, artefactos, cachés ni logs. Revocar token de lectura antes de generación; descargar solo blobs autorizados, comprobar SHA/preimágenes y excluir secretos, datos personales y archivos protegidos. Usar runner efímero; no compartir caché con código no confiable.

## Entrada, ejecución y retorno

1. Coordinador prepara manifest con contrato existente: task_id, repo/base SHA, rutas, preimágenes, aceptación, límites y caducidad máxima 14 días. Propietario revisa digest y cuota, copia manualmente el paquete al ejecutor por canal bajo su control. Ningún trigger desde comentarios/PR del repo de coordinación; solo inicio manual del propietario sobre SHA confiable.
2. Puerta valida identidad, digest, caducidad, alcance, política y registro persistente de intentos; reserva ID/digest de forma atómica antes de invocar. Concurrencia serial no sustituye ledger. Ante estado ambiguo, detener y conciliar, nunca repetir automáticamente.
3. Generar propuesta estructurada; comprobar rutas, tamaños y preimágenes con código confiable. Transferir únicamente propuesta validada al verificador separado; usar arnés existente y sus límites documentados, no tratar tests como prueba absoluta de seguridad.
4. Retorno manual por propietario: paquete de evidencia con task_id, digest, SHA base/control, run ID, estado, hashes de propuesta/blobs, resultados de pruebas, modelo solicitado/servido si conocido, cuota/consumo observado o desconocido. Validar esquema y tamaño, eliminar secretos/PII; no publicar logs crudos ni enlaces privados como requisito para agentes. Propietario verifica procedencia en ejecutor y entrega paquete por canal privado; registrar hash del paquete y recibo en coordinación. No credencial de escritura cruzada ni callback automático. Materialize/check existentes deben validar evidencia y diff; cualquier adaptación del formato requiere autorización posterior. Sin retorno autenticado o evidencia suficiente, bloquear publicación.
5. Coordinador publica draft únicamente con autorización local, CI y Codex sobre SHA final; propietario decide merge. Reconciliar ledger y recibo; no borrar evidencia ni reintentar tras pérdida de retorno.

## Pasos futuros exclusivos del propietario

- Confirmar identidad real de cada conector y que su instalación permite excluir el ejecutor. Si no, detener.
- Tras autorización nueva, crear repo privado separado, restringir acceso, proteger rama de control contra cambios de agentes y revisar workflow fijado por SHA. No usar triggers pull_request_target/workflow_run con checkout no confiable.
- Configurar personalmente credenciales mínimas, rotación y revocación; no copiarlas al repo actual. Mantener dispatch histórico suspendido.
- Comprobar límites de facturación y cuota antes de habilitar Actions o Claude; aprobar prueba sintética sin datos reales y sin acceso a otros proyectos.
- Revisar resultados negativos y positivos, aprobar o rechazar puesta en marcha. Ningún paso de esta lista se ejecuta en T4.

## Coste y condiciones de parada

Diseño sin infraestructura nueva. Objetivo de operación: 0 € incremental, no garantía acreditada. GitHub privado consume cuota de cómputo y almacenamiento; verificar presupuesto con bloqueo efectivo de cargos adicionales y saldo incluido, y Claude con uso extra desactivado. Si no se puede acreditar bloqueo de sobrecoste o cuota suficiente, no ejecutar. No API de pago, GPU, runner premium ni suscripción nueva. Registrar consumo real; no equiparar coste desconocido a cero.

## Pruebas de aceptación futuras (no ejecutadas)

| Prueba | Resultado exigido |
|---|---|
| Desde cada identidad real de agente, consultar repo privado, refs, runs, artefactos y secretos | Denegación 403/404 y comprobación de que no existe acceso alternativo por token heredado; usar canarios sintéticos, nunca secretos reales |
| Intentar escribir workflow, lanzar ejecución o modificar permisos desde agente | Denegado; comprobar auditoría y ausencia de run |
| Token temporal de lectura contra otro repo y escritura en destino | Denegado; revocación comprobada |
| Propuesta sintética intenta leer env, filesystem externo, socket, red y credenciales | Sin acceso; verificador falla cerrado si aislamiento no acreditado; inspeccionar logs sanitizados |
| Manifest alterado, expirado, ruta protegida, preimagen distinta o ID repetido | Rechazo previo a modelo; ledger conserva intento único |
| Retorno corrupto, truncado, de otro SHA o con canario sensible | Rechazo antes de materialize; ningún dato sensible publicado |
| Interrupción entre reserva, generación y retorno | Conciliación sin segunda invocación ni PR duplicada |
| Cuota desconocida o límite de gasto no acreditado | Bloqueo antes de ejecución |

Registrar fecha, identidad efectiva, SHA de control, recibos y resultado esperado/observado sin secretos. Un 404 aislado no demuestra ausencia de acceso por todas las identidades. Las pruebas deben repetirse tras cambios de permisos. Riesgo residual: compromiso del propietario, proveedor, cliente confiable o aislamiento; no afirmar inaccesibilidad absoluta. D1 permanece diseño hasta autorización y evidencia.

Fuentes consultadas 2026-12-24: [seguridad GitHub Actions](https://docs.github.com/en/actions/reference/security/secure-use), [facturación Actions](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [referencia interna](dispatch.md). La experiencia comunitaria de [sobrecostes](https://www.reddit.com/r/EntrepreneurRideAlong/comments/1yndr29/a_reminder_to_set_a_budget_on_github_actions/) es anecdótica, no prueba de nuestra facturación.
