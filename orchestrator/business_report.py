"""The one page the owner reads: what changed, where to work, what to stop, what to decide, what is missing.

    python3 -m orchestrator.business_report PORTFOLIO.json [--case CASE.json]...

It only words what `portfolio` and `business_case` answered; it decides nothing. Lists are cut to stay
within a page and say how much was left out. Exit code: 0 written, 2 refused.
"""

import argparse
import sys
from pathlib import Path

from . import business_case, decision, portfolio
from .data_contract import parse_date, read_json, require

MOST = 5  # lines of a list before it is cut
_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
           "noviembre", "diciembre")
_PHASES = {"discovery": "descubrimiento", "validation": "validación", "construction": "construcción",
           "launch": "lanzamiento", "growth": "crecimiento", "maintenance": "mantenimiento", "exit": "salida"}
_STATUS = {"active": "activo", "paused": "en pausa", "frozen": "congelado"}
_KINDS = {"synthetic": "SIMULACIÓN. Empresas, clientes y cifras inventados: no describe ningún negocio real.",
          "estimated": "ESTIMACIÓN. Cifras calculadas, no comprobadas.", "real": "Datos reales."}
_RULES = {"incident": "incidente", "unblock": "desbloquea otras cosas", "owner": "lo pediste tú"}
_ALERTS = {
    "outage": "hay una caída sin resolver", "security": "hay un problema de seguridad abierto",
    "unexpected_spend": "hay un gasto inesperado", "charge_failed": "ha fallado un cobro",
    "exit_criterion_met": "cumple el criterio de salida que se fijó",
    "inactive": "lleva dos semanas o más sin actividad",
    "kpi_outside_limits": "su indicador principal está fuera de los límites",
    "next_action_overdue": "su siguiente paso está fuera de plazo",
}
_GAPS = {
    "exit_criterion_unknown": "si cumple el criterio de salida", "activity_unknown": "última actividad",
    "kpi_missing": "indicador principal", "kpi_unknown": "valor del indicador principal",
    "kpi_sample_too_small": "más datos del indicador principal",
    "goal": "objetivo", "next_action.text": "siguiente paso", "next_action.owner": "responsable del siguiente paso",
    "cash_collected_eur": "dinero cobrado", "cost_eur": "coste",
}
_DECISIONS = {"continue": "Continuar", "change": "Cambiar antes de seguir", "stop": "Parar",
              "gather": "Todavía no decidir: falta información"}
# Reason: (why, what to do about it).
_REASONS = {
    "collects_with_margin": ("cobra y le queda margen", "seguir igual"),
    "interest_is_not_payment": ("hay interés, pero nadie ha pagado aún", "probar si alguien paga"),
    "blocked_legal": ("hay un impedimento legal", "no seguir mientras exista"),
    "blocked_safety": ("hay un problema de seguridad", "no seguir mientras exista"),
    "experiment_failed": ("la prueba no llegó al mínimo que se fijó antes de empezar",
                          "cerrar y anotar lo aprendido"),
    "no_channel": ("no hay forma viable de llegar a los clientes", "parar o buscar otro canal"),
    "experiment_between_thresholds": ("la prueba quedó a medias entre seguir y parar",
                                      "cambiar una sola cosa y repetir la prueba"),
    "clients_not_paying": ("hay clientes, pero no han pagado", "arreglar las condiciones de cobro"),
    "offer_not_accepted": ("hay propuestas, pero nadie acepta", "revisar oferta, encaje y precio"),
    "meetings_without_offer": ("hay reuniones, pero no se llega a proponer nada", "revisar a quién se recibe"),
    "replies_without_meeting": ("responden, pero no aceptan reunirse", "revisar la invitación"),
    "contacts_without_reply": ("nadie responde", "revisar a quién se escribe y el mensaje"),
    "nobody_contacted": ("todavía no se ha contactado con nadie", "no sacar conclusiones"),
    "spends_more_than_it_collects": ("en el periodo ha salido más dinero del que ha entrado",
                                     "recortar gastos o cobrar más antes de crecer"),
    "collects_late": ("una parte alta de lo facturado está vencida", "resolver los cobros antes de crecer"),
    "delivery_too_expensive": ("servir a cada cliente cuesta demasiado",
                               "automatizar o subir el precio antes de crecer"),
    "customers_leave": ("se van demasiados clientes", "mejorar el servicio o cambiar de tipo de cliente"),
    "acquisition_too_expensive": ("conseguir cada cliente cuesta demasiado", "buscar un canal más barato"),
}
_MISSING = {
    "experiment.result": "terminar la prueba con muestra suficiente",
    "money.collected_eur": "saber cuánto se ha cobrado",
    "money.net_cash_eur": "saber cuánto se ha pagado",
    "money.overdue_share": "saber qué facturas están vencidas", "money.gross_margin": "saber cuánto cuesta servir",
    "money.monthly_churn": "más meses de clientes para saber si se quedan",
    "money.payback_months": "saber cuánto cuesta conseguir un cliente",
    "money.ltv_to_cac": "saber cuánto deja un cliente en total",
    "money.owner_time": "poner precio a tus horas",
    "funnel.contactos": "saber cuántos contactos hubo", "funnel.respuestas": "saber cuántas respuestas hubo",
    "funnel.reuniones": "saber cuántas reuniones hubo", "funnel.propuestas": "saber cuántas propuestas hubo",
    "funnel.clientes": "saber cuántos clientes hubo",
}


def _plain(text):
    """Project text must not become formatting, links or new lines."""
    return " ".join("".join(" " if c in "*_`[]<>|#\\" else c for c in str(text)).split())


def _date(text):
    day = parse_date(text)
    return f"{day.day} de {_MONTHS[day.month - 1]} de {day.year}"


def _number(value, digits=0):
    text = f"{value:,.{0 if value == int(value) else digits}f}"
    return text.replace(",", " ").replace(".", ",").replace(" ", ".")


def _eur(value, sign=False):
    if value is None:
        return "sin dato"
    text = _number(abs(value), 2) + " €"
    return ("−" if value < 0 else "+" if sign and value > 0 else "") + text


def _percent(value):
    return "sin dato" if value is None else _number(round(value * 100, 1), 1) + " %"


def _count(value):
    return "sin dato" if value is None else _number(value)


def _cut(lines, nothing):
    if not lines:
        return [nothing]
    extra = len(lines) - MOST
    return lines[:MOST] + ([f"- Y {extra} más."] if extra > 0 else [])


def _join(items):
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + (" e " if items[-1].lower().startswith(("i", "hi")) else " y ") + items[-1]


def _changes(review):
    lines = ["| Proyecto | Cobrado | Coste | Resultado |", "|---|---:|---:|---:|"]
    # The active ones first, then by name; never dropped in silence.
    order = sorted(review["projects"], key=lambda p: (list(_STATUS).index(p["status"]), p["project"]))
    for item in order[:2 * MOST]:
        def cell(name):
            change = item[f"{name}_change_eur"]
            total = item["cash_collected_eur" if name == "cash" else "cost_eur"]
            if change is None and total is not None:
                return _eur(total) + " (cambio sin dato)"
            return _eur(total) + (f" ({_eur(change, sign=True)})" if change else "")
        lines.append(f"| {item['project']} ({_PHASES[item['phase']]}, {_STATUS[item['status']]}) | {cell('cash')} "
                     f"| {cell('cost')} | {_eur(item['margin_eur'])} |")
    if len(order) > 2 * MOST:
        lines += ["", f"Y {len(order) - 2 * MOST} proyectos más."]
    risks = [f"- **{a['project']}**: {_ALERTS[a['type']]}{'' if a['new'] else ' (ya avisado)'}."
             for a in review["alerts"] if a["level"] in ("now", "today", "week")]
    return lines + ["", "Entre paréntesis, el cambio desde el informe anterior."] \
        + ["", *_cut(risks, "Riesgos: ningún aviso abierto.")]


def _stopping(cases):
    return {c["project"] for c in cases if c["decision"]["decision"] == "stop"}


def _where(focus, cases):
    lines = []
    for slot, name in (("main", "Principal"), ("validation", "En validación")):
        step = focus[slot]
        if step and step["project"] in _stopping(cases):
            lines.append(f"- {name}: nada en **{step['project']}** hasta que decidas si se para (punto 4).")
        elif step:
            why = _RULES[step["rule"]] if step["rule"] else f"{_number(step['score'], 1)} puntos"
            lines.append(f"- {name}: **{step['project']}**. {_plain(step['text'])} ({why}).")
    if focus["later"]:
        lines.append(f"- Después: {len(focus['later'])} tarea(s) más en espera.")
    if focus["held"]:
        names = sorted({step["project"] for step in focus["held"]})
        lines.append(f"- Sin trabajo asignado aunque puntúe alto: {_join(names)}, por estar parado o para cerrar.")
    if focus["incomplete"]:
        lines.append(f"- Sin puntuar por falta de datos: {len(focus['incomplete'])} tarea(s).")
    return lines or ["Ninguna tarea que se pueda recomendar."]


def _steps(review, cases):
    """The next step written in the card of each project that is not frozen, with who does it and when."""
    lines = []
    for item in review["projects"]:
        step = item["next_action"]
        if item["status"] == "frozen" or item["project"] in _stopping(cases) or not step["text"].strip():
            continue
        who = _plain(step["owner"]) or "sin responsable"
        when = _date(step["due"]) if step["due"] else "sin fecha"
        lines.append(f"- **{item['project']}**: {_plain(step['text'])} ({who}, {when}).")
    return ["", "Siguiente paso anotado en cada ficha:", "", *_cut(lines, "")] if lines else []


def _stops(review, cases):
    lines = [f"- **{a['project']}**: {_ALERTS[a['type']]}{'' if a['new'] else ' (ya avisado)'}."
             for a in review["alerts"] if a["level"] == "stop"]
    lines += [f"- **{c['project']}**: {_REASONS[c['decision']['reasons'][0]][0]}."
              for c in cases if c["decision"]["decision"] == "stop"]
    return _cut(lines, "Nada.")


def _questions(review, cases):
    asked = [f"¿Cierro **{a['project']}**? Recomiendo que sí: {_ALERTS[a['type']]}."
             for a in review["alerts"] if a["level"] == "stop"]
    status = {p["project"]: p["status"] for p in review["projects"]}
    stopping = _stopping(cases)
    # One question per project: closing it wins, then a case that says stop, then the alert that doubts of it.
    closing = {a["project"] for a in review["alerts"] if a["level"] == "stop"}
    doubted = {a["project"] for a in review["alerts"] if a["level"] == "question"} - closing - stopping
    for case in cases:
        chosen = case["decision"]
        if case["project"] in closing | doubted:
            continue
        if status[case["project"]] != "active" and chosen["decision"] != "stop":
            # Only the owner reactivates it, so its figures must not read as a push to do so.
            asked.append(f"**{case['project']}** está {_STATUS[status[case['project']]]}. ¿Lo dejas así? Recomiendo que "
                         f"sí. Su caso, si lo reactivas: {_DECISIONS[chosen['decision']].lower()}.")
            continue
        advice = {"continue": "¿Seguimos con **{}**? Recomiendo que sí" + (
                      "." if chosen["may_grow"] else ", pero sin ampliarlo todavía."),
                  "change": "¿Cambiamos **{}** antes de seguir? Recomiendo que sí.",
                  "stop": "¿Paramos **{}**? Recomiendo que sí.",
                  "gather": "¿Esperamos a tener más datos de **{}**? Recomiendo que sí."}[chosen["decision"]]
        asked.append(advice.format(case["project"]))
    # Asking to pause what section 2 says to work on would contradict the page.
    chosen = {s["project"] for s in (review["focus"]["main"], review["focus"]["validation"]) if s}
    asked += [f"¿Continúa, se pausa o se cierra **{a['project']}**? {_ALERTS[a['type']].capitalize()}. Recomiendo "
              + ("dar solo el paso del punto 2 y volver a decidir." if a["project"] in chosen else "pausarlo.")
              for a in review["alerts"] if a["level"] == "question" and a["project"] in doubted]
    if any(c["decision"]["criteria_status"] == "proposed" for c in cases):
        asked.append("¿Apruebas los límites con los que se decide? Son una propuesta; están al final.")
    return [f"{n}. {text}" for n, text in enumerate(asked, 1)]


def _gaps(review, cases):
    by_project = {}
    for item in review["projects"]:
        # `portfolio` keeps quiet about a stopped project, but the page shows its money as unknown.
        unknown = [_GAPS[name] for name in ("cash_collected_eur", "cost_eur") if item[name] is None]
        if item["status"] != "active" and unknown:
            by_project[item["project"]] = unknown
    for alert in review["alerts"]:
        if alert["level"] == "gap":
            name = alert["reference"] if alert["type"] == "field_missing" else alert["type"]
            by_project.setdefault(alert["project"], []).append(_GAPS[name])
    for case in cases:
        if case["decision"]["missing"]:
            by_project.setdefault(case["project"], []).extend((_MISSING[m] for m in case["decision"]["missing"]))
    return _cut([f"- **{name}**: {_join(items)}." for name, items in sorted(by_project.items())], "Ninguno.")


def _case(case):
    tested, money, chosen, plan = case["experiment"], case["money"], case["decision"], case["plan"]
    evidence, counts = case["opportunity"], case["funnel"]
    full = money["gross_margin_full"] is not None
    margin = money["gross_margin_full"] if full else money["gross_margin"]
    why = [_REASONS[r] for r in chosen["reasons"]]
    against = evidence["counterevidence"]
    cautious = ", sin ampliarlo todavía" if chosen["decision"] == "continue" and not chosen["may_grow"] else ""
    lines = [
        f"## Caso: {case['project']}", "",
        f"**{_DECISIONS[chosen['decision']]}.** " + (
            f"Motivo: {_join([w for w, _ in why])}. " if why else "")
        + (f"Qué hacer: {_join([a for _, a in why])}{cautious}. " if why else "")
        + (f"Falta: {_join([_MISSING[m] for m in chosen['missing']])}." if chosen["missing"] else ""), "",
        f"- **Problema:** {_plain(evidence['problem'])}. Solidez de la evidencia: {evidence['strength']} de 6. "
        + (f"En contra: {_plain(against[0])}." if against else "En contra: no se ha buscado."),
        f"- **Prueba:** {_plain(plan['offer'])}, {_eur(plan['price_eur'])}. "
        f"Se cuenta como acierto: {_plain(plan['success']).lower()}. "
        f"Lo lograron {_count(tested['successes'])} de {_count(tested['sample'])}"
        + (f" ({_percent(tested['rate'])}; con tan pocos casos, entre {_percent(tested['interval_95'][0])} y "
           f"{_percent(tested['interval_95'][1])})" if tested["rate"] is not None else "")
        + f". Antes de empezar se fijó seguir desde el {_percent(plan['continue_from'])} y parar por debajo del "
        f"{_percent(plan['stop_below'])}."
        + (f" Costó más del máximo fijado, {_eur(plan['max_cost_eur'])}." if tested["over_budget"] else ""),
        f"- **Venta:** {_count(counts['contactos'])} contactos, {_count(counts['respuestas'])} respuestas, "
        f"{_count(counts['reuniones'])} reuniones, {_count(counts['propuestas'])} propuestas y "
        f"{_count(counts['clientes'])} clientes.",
        f"- **Dinero:** cobrado {_eur(money['collected_eur'])}; vencido sin cobrar {_eur(money['overdue_eur'])}; "
        f"caja final {_eur(money['closing_cash_eur'])}. Margen {_percent(margin)}"
        f"{' contando' if full else ' sin contar'} tus horas. Conseguir un cliente cuesta "
        f"{_eur(money['cac_full_eur'] if full else money['cac_eur'])}. "
        + ("Vende por debajo de lo que cuesta." if money["break_even_possible"] is False else
           "No se sabe cuántos clientes hacen falta para cubrir los gastos fijos."
           if money["break_even_customers"] is None else
           f"Cubre sus gastos fijos con {_count(money['break_even_customers'])} clientes; tiene "
           f"{_count(money['active_customers'])}."),
        f"- **Lección:** se guarda esta decisión con sus motivos hasta el {_date(case['lesson']['expires_at'])}, "
        f"solo para {case['project']}. Lecciones anteriores en vigor: {len(case['earlier_lessons'])}.",
    ]
    return lines


def _criteria(cases):
    if not cases:
        return []
    chosen = cases[0]["decision"]
    limits = chosen["criteria"]
    state = "aprobados" if chosen["criteria_status"] == "approved" else "propuestos, sin aprobar"
    return ["", f"_Límites {state}: margen mínimo {_percent(limits['min_gross_margin'])}; bajas máximas "
            f"{_percent(limits['max_monthly_churn'])} al mes, con al menos {_count(limits['min_customer_months'])} "
            f"meses de cliente; un cliente debe dejar {_number(limits['min_ltv_to_cac'], 1)} veces lo que cuesta y "
            f"recuperarse en {_count(limits['max_payback_months'])} meses; vencido máximo "
            f"{_percent(limits['max_overdue_share'])}._"]


def write(review, cases=()):
    """Markdown of the page, from the answers of `portfolio.review` and `business_case.run`."""
    known = {item["project"] for item in review["projects"]}
    require(all(c["kind"] == review["kind"] for c in cases), "report_mixes_kinds")
    require(all(c["project"] in known for c in cases), "case_outside_the_portfolio")
    require(len({c["project"] for c in cases}) == len(cases), "case_repeated")
    require(all(c["as_of"] == review["as_of"] for c in cases), "report_mixes_dates")
    questions = _questions(review, cases)
    urgent = sum(a["level"] in ("now", "today") for a in review["alerts"])
    lines = [f"# Informe de negocio · {_date(review['as_of'])}", "", f"> **{_KINDS[review['kind']]}**", "",
             f"**En breve:** decisiones tuyas, {len(questions)}; avisos urgentes, {urgent}; proyectos, "
             f"{len(review['projects'])}.", ""]
    for title, body in (("1. Qué ha cambiado", _changes(review)),
                        ("2. Dónde trabajar ahora", _where(review["focus"], cases) + _steps(review, cases)),
                        ("3. Qué parar", _stops(review, cases)),
                        ("4. Decisiones que te tocan", _cut(questions, "Ninguna.")),
                        ("5. Datos que faltan", _gaps(review, cases))):
        lines += [f"## {title}", "", *body, ""]
    for case in cases:
        lines += [*_case(case), ""]
    return "\n".join(lines[:-1] + _criteria(cases)) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m orchestrator.business_report", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("portfolio")
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--criteria", default=decision.CRITERIA)
    args = parser.parse_args(argv)
    try:
        def read(path):
            return read_json(Path(path).read_text(encoding="utf-8"))
        criteria = decision.load_criteria(args.criteria)
        cases = [business_case.run(read(path), criteria) for path in args.case]
        page = write(portfolio.review(read(args.portfolio)), cases)
    except (OSError, ValueError, TypeError) as error:
        # Our own codes carry no data; any other message could.
        reason = str(error) if type(error) is ValueError else type(error).__name__
        print(f"business report refused: {reason}", file=sys.stderr)
        return 2
    print(page, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
