from apscheduler.schedulers.background import BackgroundScheduler

from . import config, context, db, gittool, paths, study, text

_state = {"scheduler": None}


def push(kind, title, body):
    db.run(
        "INSERT INTO notifications(kind,title,body,created_at,delivered) VALUES(?,?,?,?,0)",
        (kind, title, body, db.stamp()),
    )


def pending_notifications():
    found = db.rows("SELECT * FROM notifications WHERE delivered=0 ORDER BY id")
    for n in found:
        db.run("UPDATE notifications SET delivered=1 WHERE id=?", (n["id"],))
    return found


def dirty_repos():
    return gittool.dirty_repos([(a["name"], a["path"]) for a in paths.aliases()])


def briefing_text():
    now = config.now()
    lines = [context.weather_text(context.weather())]
    news = context.local_news(5)
    if news:
        lines.append(f"Notícias locais ({context.city_name()}):")
        lines += [f"  {i}. {n['title']}" for i, n in enumerate(news, 1)]
    dirty = dirty_repos()
    if dirty:
        lines.append("Repos com mudanças não commitadas: " + ", ".join(f"{n} ({c})" for n, c in dirty))
    today = [
        r
        for r in context.list_reminders()
        if r["due_at"] and r["due_at"][:10] == now.strftime("%Y-%m-%d")
    ]
    if today:
        lines.append("Lembretes de hoje: " + "; ".join(f"{r['due_at'][11:16]} {r['text']}" for r in today))
    return "\n".join(lines)


def run_briefing():
    push("briefing", "Briefing do dia", briefing_text())


def check_reminders():
    for r in context.due_reminders(config.now()):
        push("lembrete", "Lembrete", r["text"])


def run_study_queue():
    for result in study.run_queue():
        if result["ok"]:
            push("estudo", f"Estudei {result['topic']}", study.describe(result))


def briefing_time():
    return db.get_setting("briefing_time", "08:00")


def schedule_briefing(hhmm=None):
    if hhmm:
        db.set_setting("briefing_time", hhmm)
    sched = _state["scheduler"]
    if sched is None:
        return
    h, m = (int(x) for x in briefing_time().split(":"))
    sched.add_job(run_briefing, "cron", hour=h, minute=m, id="briefing", replace_existing=True)


def start():
    if not config.SCHEDULER or _state["scheduler"] is not None:
        return
    from . import autonomous

    sched = BackgroundScheduler(timezone=config.tz())
    sched.add_job(autonomous.tick_safe, "interval", minutes=15, id="autonomy", max_instances=1, coalesce=True)
    sched.add_job(check_reminders, "interval", seconds=30, id="reminders", max_instances=1)
    sched.add_job(run_study_queue, "cron", hour=3, minute=0, id="study", max_instances=1)
    _state["scheduler"] = sched
    schedule_briefing()
    sched.start()


def stop():
    sched = _state["scheduler"]
    if sched is not None:
        sched.shutdown(wait=False)
        _state["scheduler"] = None
