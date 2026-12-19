import json
import re
import threading
from datetime import datetime, timedelta

from . import agents, autonomy, config, council, curiosity, db, discovery, research, routines, study, text, userprofile

ROLES = {
    "nexo": "Mantém a memória evolutiva do seu perfil: consolida o que aprendeu, esquece o que esfriou e detecta padrões de hábito.",
    "faisca": "Pesquisa novidades e estuda os seus interesses; faz perguntas de curiosidade para te conhecer melhor.",
    "forja": "Acha oportunidades perto de você com a localização autorizada e transforma objetivos em próximos passos.",
    "duvida": "Valida fontes, derruba caça-cliques e confere se o que aprendeu sobre você ainda faz sentido.",
    "eco": "Escolhe o que vale te avisar, agrupa, respeita seus horários e limites e entrega sem te encher.",
}

KIND_TITLE = {
    "novidade": "{n} achou uma novidade sobre {t}",
    "oportunidade": "{n} achou algo perto de você",
    "evento": "{n} achou um evento na sua cidade",
    "dica": "{n} tem uma dica pra hoje",
    "estudo": "{n} estudou {t} por você",
    "insight": "{n} notou um padrão seu",
}
KIND_WEIGHT = {"oportunidade": 1.1, "evento": 1.1, "dica": 1.0, "novidade": 1.0, "estudo": 0.9, "insight": 0.8}
MIN_SCORE = 0.28
MAX_PER_DELIVERY = 3
HOLD_DAYS = 2
STUDY_COOLDOWN_DAYS = 7

_lock = threading.Lock()


def now_():
    return config.now()


def name_of(agent):
    return agents.AGENT_AVATARS[agent]["name"]


def _runs(key):
    return db.get_setting(key, {}) or {}


def _mark_topic(key, label, now):
    r = _runs(key)
    r[userprofile.key_of(label)] = now.isoformat(timespec="seconds")
    db.set_setting(key, r)


def _rotate(rows, key, n):
    runs = _runs(key)
    return sorted(rows, key=lambda r: (runs.get(r["key"], ""), -r["score"]))[:n]


def run_nexo(now):
    out = []
    if not autonomy.allowed("aprender", now):
        autonomy.log("nexo", "pulou", "sem permissão para aprender")
        return out
    pruned = userprofile.maintain(now)
    seeded = userprofile.seed_history(now)
    habit = userprofile.derive_habits(now)
    autonomy.log("nexo", "consolidou", f"{pruned} sinais esquecidos, {len(seeded)} interesses vindos do histórico")
    if habit:
        peak = userprofile.peak_period()
        share = round(peak[1] * 100) if peak else 0
        out.append({
            "agent": "nexo", "kind": "insight", "topic": "hábitos",
            "title": f"Você usa o Topy mais {peak[0] if peak else 'em certos horários'} ({share}% das interações)",
            "body": "Vou priorizar meus avisos nesse período e respeitar o seu horário de silêncio.",
            "url": "", "source": "seu uso do Topy", "date": "", "age_days": 0.0, "fit_override": 0.6,
            "why": "Padrão observado no seu uso, sem guardar o conteúdo das conversas.",
        })
    return out


def run_faisca(now):
    out = []
    if not autonomy.allowed("pesquisar", now):
        autonomy.log("faisca", "pulou", "sem permissão para pesquisar")
        return out
    rows = [r for r in userprofile.active(now=now) if r["dimension"] in ("interesse", "hobby")]
    for r in _rotate(rows, "auto_topic_runs", 2):
        found = discovery.news_candidates(r["label"], 5, now)
        _mark_topic("auto_topic_runs", r["label"], now)
        autonomy.log("faisca", "pesquisou", f"«{r['label']}» (consulta enviada ao Google Notícias): {len(found)} resultados")
        out.extend(found)
    return out


def run_estudo(now):
    out = []
    if not (autonomy.allowed("pesquisar", now) and autonomy.allowed("aprender", now)):
        autonomy.log("faisca", "pulou", "estudo autônomo exige permissões de pesquisar e aprender")
        return out
    done = _runs("auto_studied")
    planned = set(db.get_setting("auto_planned", []) or [])
    for r in userprofile.active("objetivo", now=now):
        topic = discovery.goal_topic(r["label"])
        if topic and userprofile.key_of(topic) not in planned and r["confidence"] >= 0.5:
            planned.add(userprofile.key_of(topic))
            if study.queue_add(topic):
                autonomy.log("forja", "planejou", f"'{topic}' entrou na fila de estudo diário por causa do objetivo «{r['label']}»")
                out.append({
                    "agent": "forja", "kind": "dica", "topic": topic,
                    "title": f"Coloquei «{topic}» na fila de estudo diário (03:00)",
                    "body": f"Por causa do seu objetivo «{r['label']}». Pra tirar da fila: pare estudo de {topic}.",
                    "url": "", "source": "seu objetivo", "date": "", "age_days": 0.0,
                    "why": f"Você declarou o objetivo «{r['label']}».",
                })
    db.set_setting("auto_planned", sorted(planned))
    pool = [r for r in userprofile.active(now=now) if r["dimension"] in ("interesse", "hobby") and r["confidence"] >= 0.5]
    for r in sorted(pool, key=lambda r: (done.get(r["key"], ""), -r["score"])):
        last = done.get(r["key"])
        if last and (now - datetime.fromisoformat(last)).days < STUDY_COOLDOWN_DAYS:
            continue
        result = study.study(r["label"], include_news=False)
        _mark_topic("auto_studied", r["label"], now)
        if result.get("ok"):
            autonomy.log("faisca", "estudou", f"«{r['label']}»: {result['learned']} fatos e {len(result['flashcards'])} flashcards no grafo")
            links = result.get("links") or []
            out.append({
                "agent": "faisca", "kind": "estudo", "topic": r["label"],
                "title": f"Estudei «{r['label']}» e registrei {result['learned']} fatos no grafo",
                "body": text.clip(study.describe(result), 320), "url": links[0]["url"] if links else "",
                "source": ", ".join(result.get("sources") or []), "date": "", "age_days": 0.0,
            })
        else:
            autonomy.log("faisca", "estudo sem fonte", f"«{r['label']}»: {result.get('error', '')}", "aviso")
        break
    return out


def run_forja(now):
    out = []
    if not autonomy.allowed("localizacao", now):
        autonomy.log("forja", "pulou", "sem permissão de localização")
        return out
    snap = autonomy.location()
    if not snap:
        autonomy.log("forja", "pulou", "sem localização autorizada disponível (GPS/IP/cidade definida)", "aviso")
        return out
    radius = autonomy.settings()["radius_m"]
    rows = [r for r in userprofile.active(now=now) if r["dimension"] in ("interesse", "hobby")]
    city = snap["name"].split(",")[0].strip()
    for r in _rotate(rows, "auto_topic_runs_local", 2):
        places = discovery.place_candidates(snap, r["label"], radius, 2)
        events = discovery.local_candidates(r["label"], city, 2, now) if autonomy.allowed("pesquisar", now) else []
        _mark_topic("auto_topic_runs_local", r["label"], now)
        autonomy.log(
            "forja", "buscou perto", f"«{r['label']}» perto de ~({snap['lat']}, {snap['lon']}), raio {radius} m: {len(places)} locais, {len(events)} eventos"
        )
        out.extend(places + events)
    tip = discovery.weather_candidate(snap, [r["label"] for r in rows])
    if tip:
        out.append(tip)
    return out


def reject_reason(c, now):
    folded = text.fold(c["title"])
    if db.row("SELECT 1 AS x FROM auto_feed WHERE uid=?", (uid(c),)):
        return "já enviada antes"
    if c["kind"] in ("novidade", "evento"):
        host = text.fold((c.get("url") or "") + " " + (c.get("source") or ""))
        if any(b in host for b in research.LOW_QUALITY):
            return "fonte de baixa qualidade"
        if discovery.CLICKBAIT.search(folded):
            return "caça-clique"
        if c["kind"] == "novidade":
            topic_words = set(text.words(c["topic"]))
            if set(research._OFF_FOCUS.findall(folded)) - topic_words:
                return "opinião ou mercado fora do foco"
        if not research.relevant(c["topic"], c["title"], c.get("body", ""), head=10**6):
            return "não trata do tema"
        if c.get("age_days") is not None and c["age_days"] > discovery.MAX_AGE_DAYS:
            return "notícia velha"
    avoided = userprofile.aversions()
    if avoided:
        words = set(text.keywords(c["title"] + " " + c["topic"]))
        for a in avoided:
            aw = set(text.keywords(a))
            if aw and aw <= words:
                return "assunto que você disse não curtir"
    return None


def uid(c):
    day = config.now().strftime("%Y-%m-%d") if c["kind"] == "dica" and c.get("source") == "Open-Meteo" else ""
    return discovery.uid_for(c["kind"], c["title"], day)


def _similar(a, b):
    wa, wb = set(text.keywords(a)), set(text.keywords(b))
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.5


def duvida_validate(cands, now):
    kept, dropped = [], []
    seen = set()
    for c in cands:
        u = uid(c)
        if u in seen:
            dropped.append((c, "duplicada"))
            continue
        reason = reject_reason(c, now)
        if reason:
            dropped.append((c, reason))
            continue
        seen.add(u)
        kept.append(c)
    for c in kept:
        if c["kind"] in ("novidade", "evento"):
            others = {o.get("source") or o["url"] for o in kept if o is not c and o["kind"] == c["kind"] and _similar(c["title"], o["title"])}
            others.discard(c.get("source") or c["url"])
            n = 1 + len(others)
            c["evidence"] = {"fontes": n, "confirmado": n >= 2, "validado_por": "duvida"}
        else:
            c["evidence"] = {"fontes": 1, "confirmado": True, "validado_por": "duvida", "dados_estruturados": True}
    if cands:
        reasons = {}
        for _, r in dropped:
            reasons[r] = reasons.get(r, 0) + 1
        detail = f"{len(kept)} aprovadas" + (" · descartadas: " + ", ".join(f"{v}× {k}" for k, v in reasons.items()) if reasons else "")
        autonomy.log("duvida", "validou", detail)
    return kept, dropped


def _why(c):
    if c.get("why"):
        return c["why"]
    r = db.row("SELECT dimension,label,confidence FROM profile_signals WHERE key=? AND active=1 ORDER BY confidence DESC", (userprofile.key_of(c["topic"]),))
    if not r:
        return f"Combina com o que você demonstrou curtir ({c['topic']})."
    phrase = {"interesse": "demonstrou interesse em", "hobby": "tem como hobby", "objetivo": "tem como objetivo"}.get(r["dimension"], "falou de")
    return f"Você {phrase} {r['label']} (confiança {userprofile.level(r['confidence'])})."


def score(c, now):
    fit = c.get("fit_override")
    if fit is None:
        fit = max(userprofile.fit(c["topic"], now), userprofile.fit(c["title"], now))
    age = c.get("age_days")
    fresh = 1.0 if age is None else max(0.0, 1 - age / discovery.MAX_AGE_DAYS)
    trust = council.trust(c["agent"])
    corro = 1.0 if c.get("evidence", {}).get("confirmado") else 0.65
    s = (0.45 * fit + 0.2 * fresh + 0.2 * trust + 0.15 * corro) * KIND_WEIGHT.get(c["kind"], 1.0)
    if c.get("distance") is not None:
        s += 0.1 * max(0.0, 1 - c["distance"] / max(1, autonomy.settings()["radius_m"]))
    return round(min(1.0, s), 3)


def eco_store(cands, now):
    stored = []
    for c in cands:
        s = score(c, now)
        if s < MIN_SCORE:
            autonomy.log("eco", "descartou", f"«{text.clip(c['title'], 80)}» (pontuação {s} abaixo do mínimo)")
            continue
        cur = db.run(
            "INSERT OR IGNORE INTO auto_feed(uid,agent,kind,topic,title,body,url,source,score,why,evidence,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,'novo',?)",
            (uid(c), c["agent"], c["kind"], c["topic"], text.clip(c["title"], 200), c.get("body", ""), c.get("url", ""),
             c.get("source", ""), s, _why(c), json.dumps(c.get("evidence", {}), ensure_ascii=False), now.isoformat(timespec="seconds")),
        )
        if cur.rowcount:
            stored.append(db.row("SELECT * FROM auto_feed WHERE id=?", (cur.lastrowid,)))
    if stored:
        autonomy.log("eco", "selecionou", f"{len(stored)} itens guardados na aba Autonomia")
    return stored


def _notification(items):
    first = items[0]
    if len(items) == 1:
        title = KIND_TITLE.get(first["kind"], "{n} tem uma novidade").format(n=name_of(first["agent"]), t=first["topic"])
        lines = [first["title"]]
        if first["body"]:
            lines.append(first["body"])
        src = first["source"] + (" · " if first["source"] and first["url"] else "") + first["url"]
        if src:
            lines.append(src)
        lines.append("Por quê: " + first["why"])
        return title, "\n".join(lines)
    title = f"Eco juntou {len(items)} descobertas pra você"
    lines = []
    for i in items:
        lines.append(f"• {name_of(i['agent'])}: {i['title']}" + (f" — {i['url']}" if i["url"] else ""))
    return title, "\n".join(lines)


def eco_deliver(now, force=False):
    if not autonomy.allowed("notificar", now):
        return []
    s = autonomy.settings()
    if not force:
        if autonomy.in_quiet_hours(now):
            return []
        last = autonomy.last_notification()
        if last and (now - last) < timedelta(minutes=s["min_gap_minutes"]):
            return []
    budget = s["max_notifications_day"] - autonomy.notified_today(now)
    if budget <= 0:
        return []
    cutoff = (now - timedelta(days=HOLD_DAYS)).isoformat(timespec="seconds")
    ready = db.rows(
        "SELECT * FROM auto_feed WHERE status='novo' AND notified_at IS NULL AND created_at >= ? ORDER BY score DESC, id DESC", (cutoff,)
    )
    if not force and not userprofile.good_hour(now):
        ready = [r for r in ready if r["score"] >= 0.7]
    chosen = ready[: min(budget, MAX_PER_DELIVERY)]
    if not chosen:
        return []
    title, body = _notification(chosen)
    routines.push("autonomia", title, body)
    stamp = now.isoformat(timespec="seconds")
    for r in chosen:
        db.run("UPDATE auto_feed SET notified_at=? WHERE id=?", (stamp, r["id"]))
    autonomy.log("eco", "avisou", f"{len(chosen)} item(ns): " + "; ".join(text.clip(r["title"], 60) for r in chosen))
    return chosen


def tick(now=None, force=False, only=None):
    now = now or now_()
    if not autonomy.enabled(now):
        return {"ran": [], "reason": "autonomia desligada ou pausada"}
    if not _lock.acquire(blocking=False):
        return {"ran": [], "reason": "já existe um ciclo em andamento"}
    try:
        ran, cands, errors = [], [], []

        def task(name, fn):
            if only and name not in only:
                return
            if not (force or autonomy.due(name, now)):
                return
            try:
                cands.extend(fn() or [])
                ran.append(name)
                autonomy.mark_run(name, now)
            except Exception as e:
                errors.append(f"{name}: {type(e).__name__}")
                autonomy.log("sistema", f"falha em {name}", f"{type(e).__name__}: {e}", "erro")

        task("manutencao", lambda: run_nexo(now))
        task("pesquisa", lambda: run_faisca(now))
        task("estudo", lambda: run_estudo(now))
        task("proximidade", lambda: run_forja(now))
        kept, dropped = duvida_validate(cands, now)
        stored = eco_store(kept, now)
        notified = eco_deliver(now, force)
        asked = None
        if not only or "pergunta" in only:
            if force or autonomy.due("pergunta", now):
                try:
                    asked = curiosity.ask(now, force)
                    if asked["asked"]:
                        ran.append("pergunta")
                        autonomy.mark_run("pergunta", now)
                except Exception as e:
                    errors.append(f"pergunta: {type(e).__name__}")
                    autonomy.log("sistema", "falha em pergunta", f"{type(e).__name__}: {e}", "erro")
        return {
            "ran": ran, "candidatos": len(cands), "descartados": len(dropped), "guardados": len(stored),
            "avisos": len(notified), "pergunta": (asked or {}).get("asked", False),
            "pergunta_motivo": (asked or {}).get("reason"), "erros": errors,
        }
    finally:
        _lock.release()


def tick_safe():
    try:
        return tick()
    except Exception as e:
        autonomy.log("sistema", "falha no ciclo", f"{type(e).__name__}: {e}", "erro")
        return {"ran": [], "erros": [type(e).__name__]}


def feed(limit=40, status=None):
    if status:
        rows = db.rows("SELECT * FROM auto_feed WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
    else:
        rows = db.rows("SELECT * FROM auto_feed WHERE status!='dispensado' ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        try:
            r["evidence"] = json.loads(r["evidence"] or "{}")
        except ValueError:
            r["evidence"] = {}
        r["agent_name"] = name_of(r["agent"]) if r["agent"] in agents.AGENT_AVATARS else r["agent"]
    return rows


def feedback(item_id, vote):
    r = db.row("SELECT * FROM auto_feed WHERE id=?", (item_id,))
    if not r or vote not in (-1, 1):
        return None
    if vote > 0:
        db.run("UPDATE auto_feed SET status='curtido' WHERE id=?", (item_id,))
        userprofile.adjust(r["topic"], 0.15)
        council._bump(r["agent"], hits=1)
    else:
        db.run("UPDATE auto_feed SET status='ruim' WHERE id=?", (item_id,))
        userprofile.adjust(r["topic"], -0.25)
        council._bump(r["agent"], misses=1)
    autonomy.log("eco", "aprendeu com feedback", f"{'👍' if vote > 0 else '👎'} em «{text.clip(r['title'], 60)}» ({r['topic']})")
    return db.row("SELECT * FROM auto_feed WHERE id=?", (item_id,))


def dismiss(item_id):
    return db.run("UPDATE auto_feed SET status='dispensado' WHERE id=?", (item_id,)).rowcount > 0


def mark_seen(item_id):
    return db.run("UPDATE auto_feed SET status='visto' WHERE id=? AND status='novo'", (item_id,)).rowcount > 0


def agent_cards():
    out = []
    for a in council.AGENT_ORDER:
        base = agents.AGENT_AVATARS[a]
        recent = db.rows("SELECT action,detail,status,created_at FROM auto_log WHERE agent=? ORDER BY id DESC LIMIT 3", (a,))
        out.append({
            "id": a, "name": base["name"], "color": base["color"], "image": base["image"], "role": ROLES[a],
            "trust": council.trust(a), "stats": council.stats(a), "recent": recent,
        })
    return out
