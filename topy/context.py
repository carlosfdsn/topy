import httpx

from . import config, db, research, text

WEATHER_CODES = {
    0: "céu limpo", 1: "predominantemente limpo", 2: "parcialmente nublado", 3: "nublado",
    45: "neblina", 48: "neblina com geada", 51: "garoa fraca", 53: "garoa", 55: "garoa forte",
    61: "chuva fraca", 63: "chuva", 65: "chuva forte", 66: "chuva congelante", 67: "chuva congelante forte",
    71: "neve fraca", 73: "neve", 75: "neve forte", 80: "pancadas fracas", 81: "pancadas de chuva",
    82: "pancadas fortes", 95: "trovoada", 96: "trovoada com granizo", 99: "trovoada com granizo forte",
}


def _get(url, params):
    with httpx.Client(timeout=config.HTTP_TIMEOUT, headers={"User-Agent": config.USER_AGENT}) as c:
        r = c.get(url, params=params)
        r.raise_for_status()
        return r.json()


def get_location():
    loc = db.get_setting("location")
    if loc:
        return loc
    return {"name": config.DEFAULT_CITY, "lat": config.DEFAULT_LAT, "lon": config.DEFAULT_LON}


def geocode(city):
    try:
        data = _get(
            "https://geocoding-api.open-meteo.com/v1/search",
            {"name": city, "count": 1, "language": "pt", "format": "json"},
        )
    except Exception:
        return None
    hits = data.get("results") or []
    if not hits:
        return None
    h = hits[0]
    name = h["name"] + (f", {h['admin1']}" if h.get("admin1") else "")
    return {"name": name, "lat": h["latitude"], "lon": h["longitude"]}


def set_location(city):
    loc = geocode(city)
    if loc:
        db.set_setting("location", loc)
    return loc


def weather(loc=None):
    loc = loc or get_location()
    try:
        d = _get(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": loc["lat"],
                "longitude": loc["lon"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": 1,
            },
        )
    except Exception:
        return None
    cur, day = d["current"], d["daily"]
    return {
        "name": loc["name"],
        "temp": cur["temperature_2m"],
        "feels": cur["apparent_temperature"],
        "humidity": cur["relative_humidity_2m"],
        "wind": cur["wind_speed_10m"],
        "desc": WEATHER_CODES.get(cur["weather_code"], "condição desconhecida"),
        "min": day["temperature_2m_min"][0],
        "max": day["temperature_2m_max"][0],
        "rain": (day.get("precipitation_probability_max") or [None])[0],
    }


def weather_text(w):
    if not w:
        return "Não consegui consultar o clima agora (sem conexão com a Open-Meteo)."
    rain = f", chance de chuva {w['rain']}%" if w["rain"] is not None else ""
    return (
        f"{w['name']}: {w['temp']:.0f}°C (sensação {w['feels']:.0f}°C), {w['desc']}, "
        f"umidade {w['humidity']}%, vento {w['wind']:.0f} km/h. "
        f"Hoje: mín {w['min']:.0f}°C, máx {w['max']:.0f}°C{rain}."
    )


def local_news(limit=5):
    loc = get_location()
    city = loc["name"].split(",")[0]
    return research.news(city, limit)


def add_note(body):
    cur = db.run(
        "INSERT INTO notes(kind,text,due_at,done,created_at) VALUES('nota',?,NULL,0,?)",
        (text.canon(body), db.stamp()),
    )
    return cur.lastrowid


def add_reminder(body, due):
    cur = db.run(
        "INSERT INTO notes(kind,text,due_at,done,created_at) VALUES('lembrete',?,?,0,?)",
        (text.canon(body), due.isoformat(timespec="minutes"), db.stamp()),
    )
    return cur.lastrowid


def list_notes():
    return db.rows("SELECT * FROM notes WHERE kind='nota' AND done=0 ORDER BY id DESC LIMIT 100")


def list_reminders():
    return db.rows(
        "SELECT * FROM notes WHERE kind='lembrete' AND done=0 ORDER BY due_at ASC LIMIT 100"
    )


def finish_note(note_id):
    return db.run("UPDATE notes SET done=1 WHERE id=? AND done=0", (note_id,)).rowcount > 0


def due_reminders(now):
    limit = now.isoformat(timespec="minutes")
    found = db.rows(
        "SELECT * FROM notes WHERE kind='lembrete' AND done=0 AND due_at <= ? ORDER BY due_at", (limit,)
    )
    for r in found:
        db.run("UPDATE notes SET done=1 WHERE id=?", (r["id"],))
    return found


def when_label(iso):
    d = iso.replace("T", " ")
    return d[8:10] + "/" + d[5:7] + " " + d[11:16]
