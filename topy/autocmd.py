import re

from . import autonomous, autonomy, curiosity, db, text, userprofile

R = re.compile

ROUTES = [
    ("status", R(r"^(?:autonomia|status\s+(?:da\s+)?autonomia|topy\s+autonomous|modo\s+autonomo|como\s+esta\s+a\s+autonomia)$")),
    ("ativar", R(r"^(?:ativar|ative|ligar|ligue|habilitar|habilite)\s+(?:a\s+)?(?:autonomia|modo\s+autonomo|topy\s+autonomous)$")),
    ("desativar", R(r"^(?:desativar|desative|desligar|desligue|desabilitar|desabilite)\s+(?:a\s+)?(?:autonomia|modo\s+autonomo|topy\s+autonomous)$")),
    ("pausar", R(r"^(?:pausar|pause|pausa)\s+(?:a\s+)?autonomia(?:\s+(?:por\s+)?(?P<n>\d{1,3})\s*(?P<u>h|horas?|min|minutos?|dias?))?$")),
    ("retomar", R(r"^(?:retomar|retome|continuar|continue|despausar)\s+(?:a\s+)?autonomia$")),
    ("permitir", R(r"^(?:permitir|permita|autorizar|autorize|liberar|libere)\s+(?:a\s+|o\s+)?(?:permissao\s+(?:de\s+|da\s+|do\s+)?)?(?P<p>[a-z ]{3,30})$")),
    ("revogar", R(r"^(?:revogar|revogue|retirar|retire|bloquear|bloqueie|negar|proibir)\s+(?:a\s+|o\s+)?(?:permissao\s+(?:de\s+|da\s+|do\s+)?)?(?P<p>[a-z ]{3,30})$")),
    ("perfil", R(r"^(?:meu\s+perfil|perfil\s+evolutivo|o\s+que\s+(?:voce\s+)?aprendeu\s+(?:sobre|de)\s+mim|o\s+que\s+voce\s+sabe\s+dos\s+meus\s+gostos)$")),
    ("esquecer_tudo", R(r"^(?:esqueca|esquecer|apague|apagar)\s+(?:tudo|todo\s+o\s+meu\s+perfil|meu\s+perfil|tudo\s+sobre\s+mim)$")),
    ("esquecer", R(r"^(?:esqueca|esquecer|apague\s+do\s+perfil|remova\s+do\s+perfil)\s+(?P<t>.+)$")),
    ("responder", R(r"^(?:responder|resposta|respondo)\s*(?P<t>.+)$")),
    ("pular", R(r"^(?:pular|ignorar|pule)\s+(?:a\s+)?pergunta$")),
    ("perguntas", R(r"^(?:perguntas\s+(?:pendentes|abertas)|minhas\s+perguntas|o\s+que\s+voce\s+quer\s+saber)$")),
    ("descobertas", R(r"^(?:descobertas|novidades|recomendacoes|o\s+que\s+voce\s+achou)$")),
    ("rodar", R(r"^(?:rodar|rode|execute|executar|inicie|iniciar)\s+(?:a\s+)?autonomia(?:\s+agora)?$")),
    ("silencio", R(r"^(?:horario\s+de\s+)?silencio\s+(?:das\s+|de\s+)?(?P<a>\d{1,2})(?:h|\s+(?P<am>\d{2}))?\s*(?:as|a|ate)\s+(?:as\s+)?(?P<b>\d{1,2})(?:h|\s+(?P<bm>\d{2}))?$")),
]


def _hhmm(h, m):
    return f"{int(h):02d}:{int(m or 0):02d}"


def h_status(c):
    s = autonomy.status()
    perms = ", ".join(f"{k}: {'sim' if v else 'não'}" for k, v in s["permissions"].items())
    if not s["enabled"]:
        head = "Autonomia desligada. Pra ligar: 'ativar autonomia' (pesquisa, aprendizado, perguntas e avisos; localização você libera à parte)."
    elif s["paused_until"]:
        head = f"Autonomia pausada até {s['paused_until'].replace('T', ' ')}. 'retomar autonomia' volta ao normal."
    else:
        head = "Autonomia ativa: os cinco agentes trabalham em segundo plano."
    lines = [head, f"Permissões — {perms}.", f"Silêncio: {s['quiet_hours']['start']} às {s['quiet_hours']['end']}. "
             f"Hoje: {s['today']['notificacoes']}/{s['limits']['max_notifications_day']} avisos, {s['today']['perguntas']}/{s['limits']['max_questions_day']} perguntas."]
    if s["location"]:
        lines.append(f"Localização autorizada: {s['location']['name']} ({s['location']['source']}, precisão {s['location']['precision']}).")
    return "\n".join(lines), "autonomia", None


def h_ativar(c):
    autonomy.enable(True)
    return ("Autonomia ligada. Liberei: pesquisar, aprender, perguntar e notificar. A localização continua desligada: "
            "diga 'permitir localizacao' se quiser oportunidades perto de você. Controle tudo na aba Autonomia; "
            "'desativar autonomia' desliga na hora."), "autonomia", None


def h_desativar(c):
    autonomy.disable()
    return "Autonomia desligada. Nenhum agente trabalha em segundo plano até você ligar de novo. O que aprendi continua salvo (apague com 'esqueça tudo').", "autonomia", None


def h_pausar(c):
    n, u = c.get("n"), (c.get("u") or "h")
    minutes = 240
    if n:
        minutes = int(n) * (1 if u.startswith("min") else 1440 if u.startswith("dia") else 60)
    autonomy.pause(minutes)
    return f"Autonomia pausada por {minutes // 60 if minutes >= 60 else minutes}{'h' if minutes >= 60 else ' min'}.", "autonomia", None


def h_retomar(c):
    autonomy.resume()
    return "Autonomia retomada.", "autonomia", None


def h_permitir(c):
    perm = autonomy.resolve_permission(c.get("p"))
    if not perm:
        return None
    if not autonomy.settings()["enabled"]:
        autonomy.enable(False)
    autonomy.grant(perm, True)
    extra = ""
    if perm == "localizacao":
        snap = autonomy.location()
        extra = (f" Vou usar só {snap['name']} (arredondada, ~1 km)." if snap
                 else " Ainda não tenho uma localização: permita o GPS no navegador ou diga 'minha cidade é <cidade>'.")
    return f"Permissão concedida: {autonomy.PERMISSIONS[perm]}.{extra}", "autonomia", None


def h_revogar(c):
    perm = autonomy.resolve_permission(c.get("p"))
    if not perm:
        return None
    autonomy.grant(perm, False)
    return f"Permissão revogada: {autonomy.PERMISSIONS[perm]}." + (" Apaguei a localização guardada." if perm == "localizacao" else ""), "autonomia", None


def h_perfil(c):
    return userprofile.summary(), "perfil", None


def h_esquecer_tudo(c):
    return ("Isso apaga todo o seu perfil, perguntas, descobertas e registros da autonomia. Confirma?", "autonomia",
            {"confirm": {"kind": "auto_wipe", "payload": {}, "label": "Apagar tudo da autonomia"}})


def h_esquecer(c):
    t = c.get("t")
    n = userprofile.forget_label(t)
    if n:
        autonomy.log("nexo", "esqueceu", t)
        return f"Esqueci '{t}' ({n} registro{'s' if n > 1 else ''}).", "perfil", None
    return f"Não tenho '{t}' no seu perfil.", "perfil", None


def h_responder(c):
    q = curiosity.latest_open()
    if not q:
        return "Não tenho nenhuma pergunta esperando resposta agora.", "autonomia", None
    r = curiosity.answer(q["id"], c.get("t"))
    if not r:
        return "Essa pergunta já foi encerrada.", "autonomia", None
    if r["status"] == "respondida":
        return f"Anotado, valeu! Aprendi: {', '.join(r['learned'])}.", "autonomia", None
    return f"Beleza, não guardei nada ({r['note']}).", "autonomia", None


def h_pular(c):
    q = curiosity.latest_open()
    if not q:
        return "Não tenho nenhuma pergunta esperando resposta agora.", "autonomia", None
    curiosity.skip(q["id"])
    return "Pulei essa pergunta.", "autonomia", None


def h_perguntas(c):
    qs = curiosity.asked_open()
    if not qs:
        return "Nenhuma pergunta aberta. Quando eu tiver curiosidade, aviso.", "autonomia", None
    return "\n".join(f"{i}. {autonomous.name_of(q['agent'])}: {q['question']}" for i, q in enumerate(qs, 1)) + "\nResponda com: responder <resposta>", "autonomia", None


def h_descobertas(c):
    items = autonomous.feed(6)
    if not items:
        return "Ainda não tenho descobertas. Com a autonomia ligada, os agentes pesquisam em segundo plano.", "autonomia", None
    lines = [f"• [{i['agent_name']}] {i['title']}" + (f" — {i['url']}" if i["url"] else "") for i in items]
    return "Descobertas recentes:\n" + "\n".join(lines), "autonomia", None


def h_rodar(c):
    if not autonomy.enabled():
        return "A autonomia está desligada ou pausada. Use 'ativar autonomia' ou 'retomar autonomia'.", "autonomia", None
    r = autonomous.tick(force=True)
    return (f"Rodei os agentes: {', '.join(r['ran']) or 'nada'}. Candidatos: {r.get('candidatos', 0)}, aprovados: {r.get('guardados', 0)}, "
            f"avisos: {r.get('avisos', 0)}" + (", e deixei uma pergunta pra você." if r.get("pergunta") else ".")), "autonomia", None


def h_silencio(c):
    a, b = _hhmm(c.get("a"), c.get("am")), _hhmm(c.get("b"), c.get("bm"))
    s, errors = autonomy.update({"quiet_start": a, "quiet_end": b})
    if errors:
        return "Horário inválido. Ex.: silêncio das 22h às 8h", "autonomia", None
    return f"Horário de silêncio: {a} às {b}.", "autonomia", None


HANDLERS = {name: globals()["h_" + name] for name, _ in ROUTES}


class Cmd:
    def __init__(self, match, original, lead, raw):
        self.m, self.original, self.lead, self.raw = match, original, lead, raw

    def get(self, key):
        try:
            if self.m.group(key) is None:
                return ""
        except IndexError:
            return ""
        if key in self.raw:
            s, e = self.m.span(key)
            return self.original[s + self.lead:e + self.lead].strip()
        return self.m.group(key).strip()


RAW_KEYS = {"responder": {"t"}, "esquecer": {"t"}}


def route(original):
    full = re.sub(r"[^a-z0-9\s]", " ", text.fold(original or ""))
    lead = len(full) - len(full.lstrip())
    folded = full.strip()
    if not folded:
        return None
    for name, rx in ROUTES:
        m = rx.match(folded)
        if not m:
            continue
        out = HANDLERS[name](Cmd(m, original, lead, RAW_KEYS.get(name, set())))
        if out is not None:
            return out
    return None
