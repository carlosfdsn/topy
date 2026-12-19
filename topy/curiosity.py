import json
import re
from datetime import datetime, timedelta

from . import agents, autonomy, config, council, db, routines, text, userprofile

AGENT_FOR = {"interesse": "faisca", "hobby": "faisca", "objetivo": "forja", "habito": "nexo", "preferencia": "eco"}

BANK = {
    "interesse": [
        "Quais assuntos te fazem perder a noção do tempo? Pode listar vários, separados por vírgula.",
        "Me conta: o que você tem curtido pesquisar, assistir ou aprender ultimamente?",
        "Se você tivesse uma tarde livre pra aprender qualquer coisa, o que escolheria?",
    ],
    "hobby": [
        "O que você faz nas horas vagas pra relaxar? Pode citar mais de um.",
        "Tem algum hobby ou esporte que você pratica (ou queria praticar)?",
        "No fim de semana, o que costuma ser o seu programa favorito?",
    ],
    "objetivo": [
        "Qual meta você quer bater nos próximos meses? Quanto mais concreta, melhor pra eu te ajudar.",
        "Onde você quer estar daqui a um ano, na carreira ou nos estudos?",
        "Tem algum projeto pessoal que você quer tirar do papel?",
    ],
    "habito": [
        "Em que período do dia você costuma estar mais disponível: manhã, tarde ou noite?",
        "Tem alguma rotina fixa (treino, estudo, trabalho) que eu devo respeitar nos meus avisos?",
        "Você prefere receber novidades logo cedo ou só no fim do dia?",
    ],
    "preferencia": [
        "Prefere poucos avisos por dia ou um resumo só? Me diga como quer receber as novidades.",
        "Que tipo de aviso é mais útil pra você: notícias, oportunidades perto de você ou dicas de estudo?",
    ],
}

VOICE = {
    "faisca": ["Massa te conhecer melhor! ", "Bora, uma curiosidade: ", "Show, deixa eu perguntar: "],
    "forja": ["Pra eu ser útil na prática: ", "Beleza, objetivo prático: ", "De boa, uma pergunta direta: "],
    "nexo": ["Pra calibrar meus dados: ", "Olha, preciso de um dado seu: ", "Tipo, um ajuste rápido: "],
    "duvida": ["Pô, preciso conferir uma coisa: ", "Na moral, antes de seguir: ", "Calma, quero ter certeza: "],
    "eco": ["Pra fechar a conta: ", "Resumindo o que falta: ", "Beleza, uma preferência: "],
}

FOLLOWUPS = {
    "interesse": [
        ("faisca", "gosto", "Você comentou sobre {x}. O que mais te atrai nisso: a parte técnica, a prática ou as novidades?", "preferencia"),
        ("forja", "meta", "Você tem alguma meta ou projeto ligado a {x}?", "objetivo"),
    ],
    "hobby": [
        ("nexo", "freq", "Com que frequência você curte {x}? Ex.: todo dia, fins de semana, de vez em quando.", "habito"),
        ("faisca", "mais", "Além de {x}, tem algo parecido que você curte ou queria experimentar?", "interesse"),
    ],
    "objetivo": [
        ("forja", "passo", "Sobre '{x}': qual seria o primeiro passo que dá pra dar esta semana?", "objetivo"),
    ],
}

YES = re.compile(r"^(?:sim|s|claro|com\s+certeza|ainda|continua|continuo|yes|y|pode\s+ser|uhum|aham|isso)\b")
NO = re.compile(r"^(?:nao|n|nunca|ja\s+era|nao\s+mais|deixei|abandonei|no|nope)\b")
SKIP = re.compile(r"^(?:pular|pula|pule|prefiro\s+nao|nao\s+quero\s+responder|nao\s+sei|passo|depois|skip)\b")
NEVER = re.compile(r"(?:nao\s+pergunte|nunca\s+mais|para\s+de\s+perguntar|nao\s+quero\s+(?:ser\s+)?perguntad)")
PERIODS = [
    (re.compile(r"\b(?:manha|cedo|amanhecer)\b"), "de manhã"),
    (re.compile(r"\b(?:tarde)\b"), "de tarde"),
    (re.compile(r"\b(?:noite|noturn\w*|fim\s+do\s+dia)\b"), "de noite"),
    (re.compile(r"\b(?:madrugada)\b"), "de madrugada"),
]


def now_():
    return config.now()


def blocked():
    return set(db.get_setting("auto_blocked", []) or [])


def block(qkey):
    b = blocked()
    b.add(qkey)
    db.set_setting("auto_blocked", sorted(b))


def asked_keys(days=45, now=None):
    since = ((now or now_()) - timedelta(days=days)).isoformat(timespec="seconds")
    return {r["qkey"] for r in db.rows("SELECT qkey FROM auto_questions WHERE created_at >= ?", (since,))}


def open_questions(statuses=("pendente", "feita")):
    marks = ",".join("?" * len(statuses))
    return db.rows(f"SELECT * FROM auto_questions WHERE status IN ({marks}) ORDER BY id DESC", tuple(statuses))


def asked_open():
    return db.rows("SELECT * FROM auto_questions WHERE status='feita' ORDER BY id DESC")


def get(qid):
    return db.row("SELECT * FROM auto_questions WHERE id=?", (qid,))


def _pick(options, seed):
    return options[seed % len(options)]


def phrase(agent, body, seed=0):
    return _pick(VOICE[agent], seed) + body


def candidates(now=None):
    now = now or now_()
    done = asked_keys(now=now) | blocked()
    rows = userprofile.active(now=now)
    cov = userprofile.coverage(now)
    empty = not rows
    out = []
    order = ["interesse", "hobby", "objetivo", "habito"]
    for dim in userprofile.TARGETS:
        deficit = cov[dim]["deficit"]
        if deficit <= 0:
            continue
        bonus = (4 - order.index(dim)) * 0.05 if empty else 0
        for i, body in enumerate(BANK[dim]):
            qkey = f"gap:{dim}:{i}"
            if qkey in done:
                continue
            out.append({
                "priority": round(1.0 * deficit + bonus, 3) - i * 0.01, "agent": AGENT_FOR[dim], "dimension": dim,
                "kind": "gap", "qkey": qkey, "topic": "", "question": body, "target": dim,
            })
    if not empty and userprofile.peak_period() is None and "gap:preferencia:0" not in done:
        out.append({"priority": 0.35, "agent": "eco", "dimension": "preferencia", "kind": "gap", "qkey": "gap:preferencia:0",
                    "topic": "", "question": BANK["preferencia"][0], "target": "preferencia"})
    for r in rows:
        if r["dimension"] in FOLLOWUPS and r["confidence"] >= 0.5 and r["current"] >= 0.2:
            for agent, tag, body, target in FOLLOWUPS[r["dimension"]]:
                qkey = f"follow:{tag}:{r['key']}"
                if qkey in done:
                    continue
                out.append({
                    "priority": round(0.55 * r["score"] + 0.1, 3), "agent": agent, "dimension": r["dimension"], "kind": "follow",
                    "qkey": qkey, "topic": r["label"], "question": body.format(x=r["label"]), "target": target,
                })
        stale = userprofile.decay_factor(r["dimension"], r["last_seen"], now) < 0.6
        if r["dimension"] in ("interesse", "hobby", "objetivo") and stale and r["confidence"] >= 0.5:
            qkey = f"confirm:{r['key']}:{now.strftime('%Y-%m')}"
            if qkey not in done:
                out.append({
                    "priority": round(0.7 + 0.1 * r["confidence"], 3), "agent": "duvida", "dimension": r["dimension"], "kind": "confirm",
                    "qkey": qkey, "topic": r["label"],
                    "question": f"Faz um tempo que você não fala de {r['label']}. Ainda continua no seu radar? (sim ou não)",
                    "target": r["dimension"],
                })
    return sorted(out, key=lambda c: -c["priority"])


def can_ask(now=None, force=False):
    now = now or now_()
    s = autonomy.settings()
    if not autonomy.allowed("perguntar", now):
        return "sem permissão"
    if len(asked_open()) >= 2:
        return "há perguntas esperando resposta"
    if force:
        return None
    if autonomy.in_quiet_hours(now):
        return "horário de silêncio"
    if autonomy.questions_today(now) >= s["max_questions_day"]:
        return "limite diário de perguntas"
    last = autonomy.last_question()
    if last and (now - last) < timedelta(hours=s["question_gap_hours"]):
        return "intervalo mínimo entre perguntas"
    return None


def compose(now=None):
    now = now or now_()
    pool = candidates(now)
    return pool[0] if pool else None


def create(c, now=None):
    now = now or now_()
    stamp = now.isoformat(timespec="seconds")
    seed = int(now.timestamp()) // 3600
    question = phrase(c["agent"], c["question"], seed) if c["kind"] != "confirm" else phrase("duvida", c["question"], seed)
    cur = db.run(
        "INSERT INTO auto_questions(agent,dimension,kind,qkey,topic,question,status,learned,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (c["agent"], c["dimension"], c["kind"], c["qkey"], c["topic"], question, "pendente",
         json.dumps({"target": c["target"]}), stamp),
    )
    return get(cur.lastrowid)


def deliver(q, now=None):
    now = now or now_()
    db.run("UPDATE auto_questions SET status='feita', asked_at=? WHERE id=?", (now.isoformat(timespec="seconds"), q["id"]))
    name = agents.AGENT_AVATARS[q["agent"]]["name"]
    if autonomy.allowed("notificar", now) or autonomy.allowed("perguntar", now):
        routines.push("pergunta", f"{name} quer te conhecer melhor", q["question"] + "\n(responda na aba Autonomia ou no chat com: responder <sua resposta>)")
    autonomy.log(q["agent"], "perguntou", q["question"])
    council._bump(q["agent"], questions=1)
    return get(q["id"])


def ask(now=None, force=False):
    now = now or now_()
    why = can_ask(now, force)
    if why:
        return {"asked": False, "reason": why}
    c = compose(now)
    if not c:
        return {"asked": False, "reason": "nada novo para perguntar"}
    q = deliver(create(c, now), now)
    return {"asked": True, "question": q}


def _period(raw):
    f = text.fold(raw)
    return [label for rx, label in PERIODS if rx.search(f)]


def _target(q):
    try:
        return json.loads(q.get("learned") or "{}").get("target") or q["dimension"]
    except ValueError:
        return q["dimension"]


def answer(qid, raw, now=None):
    now = now or now_()
    q = get(qid)
    if not q or q["status"] not in ("pendente", "feita"):
        return None
    body = (raw or "").strip()
    folded = " ".join(re.sub(r"[^a-z0-9\s]", " ", text.fold(body)).split())
    stamp = now.isoformat(timespec="seconds")

    def finish(status, learned, note=""):
        db.run(
            "UPDATE auto_questions SET status=?, answer=?, answered_at=?, learned=? WHERE id=?",
            (status, "" if status == "ignorada" else text.clip(body, 300), stamp, json.dumps({"target": _target(q), "itens": learned}, ensure_ascii=False), qid),
        )
        autonomy.log(q["agent"], "recebeu resposta" if status == "respondida" else "pergunta ignorada", note or ", ".join(learned) or "—")
        if status == "respondida":
            council._bump(q["agent"], hits=1)
        return {"id": qid, "status": status, "learned": learned, "note": note, "agent": q["agent"]}

    if not folded or SKIP.match(folded):
        return finish("ignorada", [], "pulada")
    if NEVER.search(folded):
        userprofile_block = q["qkey"]
        block(userprofile_block)
        return finish("ignorada", [], "não perguntar mais isso")
    if userprofile.has_secret(body) or userprofile.sensitive(body):
        return finish("ignorada", [], "conteúdo sensível: não guardei")
    learned = []
    if q["kind"] == "confirm":
        if YES.match(folded):
            userprofile.signal(q["dimension"], q["topic"], "resposta", strength=1.0, now=now)
            learned.append(f"{q['topic']}: confirmado")
        elif NO.match(folded):
            r = db.row("SELECT id FROM profile_signals WHERE dimension=? AND key=?", (q["dimension"], userprofile.key_of(q["topic"])))
            if r:
                userprofile.deactivate(r["id"])
            learned.append(f"{q['topic']}: removido")
        else:
            return finish("ignorada", [], "resposta não entendida")
        return finish("respondida", learned)
    target = _target(q)
    if target == "habito":
        periods = _period(body)
        items = [f"disponível {p}" for p in periods] or userprofile.split_items(body, 3)
    elif target == "preferencia":
        items = userprofile.split_items(body, 3) or [userprofile.clean_label(body)]
    elif q["kind"] == "follow" and target == "objetivo" and q["dimension"] == "objetivo":
        items = [userprofile.clean_label(f"{q['topic']}: {body}")]
    else:
        items = userprofile.split_items(body, 6)
    for item in items:
        if userprofile.valid_label(item):
            row = userprofile.signal(target, item, "resposta", now=now)
            if row:
                learned.append(f"{row['dimension']}: {row['label']}")
    if q["kind"] == "gap" and target == "preferencia":
        _apply_preference(folded)
    if not learned:
        return finish("ignorada", [], "não consegui extrair nada útil")
    return finish("respondida", learned)


def _apply_preference(folded):
    s = autonomy.settings()
    if re.search(r"\b(?:poucos|menos|resumo|so\s+um|um\s+so|raro|raros)\b", folded):
        s["max_notifications_day"] = min(s["max_notifications_day"], 2)
        autonomy.save(s)
        autonomy.log("eco", "ajustou", "limite diário de avisos reduzido para 2 por preferência do usuário")
    elif re.search(r"\b(?:muitos|mais\s+avisos|tudo|toda\s+hora)\b", folded):
        s["max_notifications_day"] = max(s["max_notifications_day"], 6)
        autonomy.save(s)
        autonomy.log("eco", "ajustou", "limite diário de avisos ampliado para 6 por preferência do usuário")


def skip(qid, never=False):
    q = get(qid)
    if not q or q["status"] not in ("pendente", "feita"):
        return None
    return answer(qid, "não pergunte isso mais" if never else "pular")


def latest_open():
    qs = asked_open()
    return qs[0] if qs else None


def listing(limit=30):
    return db.rows("SELECT * FROM auto_questions ORDER BY id DESC LIMIT ?", (limit,))
