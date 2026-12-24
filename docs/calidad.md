# Controles de calidad (fase P1)

Regla común: cada comprobación da `pass`, `fail` o `unknown`; lo que no se pudo comprobar nunca cuenta como correcto. El veredicto lo calcula `quality_gate`.

## Veredicto de una PR

```bash
python3 -m orchestrator.pr_quality 54                  # solo lee
python3 -m orchestrator.pr_quality 54 --publish        # lo escribe en un único comentario de la PR
python3 -m orchestrator.pr_quality 54 --diff-read SHA  # anota que se leyó ese diff y publica
```

Salida: 0 correcto, 1 falla, 3 falta algo, 2 rechazado. No fusiona.

| Comprobación | De dónde sale | Obligatoria |
|---|---|---|
| `code.tests` | Trabajo `unit` de CI en el commit exacto | Sí |
| `code.secrets` | Líneas añadidas, con `redaction` | Sí |
| `code.diff_read` | Anotación del propietario o de Claude con su cuenta, ligada al commit | Sí |
| `code.receipt` | Recibo de la cola: encargo, digest y archivos idénticos | En ramas `orch/` |
| `code.new_tests_fail_without_change` | El mismo recibo | En ramas `orch/`; en las demás, aviso |
| `code.review` | Codex, terminado en ese commit | Salvo encargos de riesgo bajo |
| `code.up_to_date` | Comparación con `main` | Aviso |

`merge` es aparte: aplica el permiso del propietario del 24/12/2026. `ready` exige CI, secretos, diff leído, recibo si lo hay, ningún hallazgo abierto y que no haya conflictos. La falta de Codex se declara, no se oculta. `needs_owner` lista los archivos que sigue decidiendo él (permisos, seguridad, workflows, reglas, ejecutor, este filtro y pruebas borradas) y `breaks_queue`, los encargos pendientes que el cambio invalidaría.

**Límites.** Que el diff se haya leído es una declaración, no una prueba. La búsqueda de secretos reconoce formas habituales, no todas. Si `main` avanza después de la CI, esta no se repite sola.
