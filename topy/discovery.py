import hashlib
import math
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx

from . import config, context, research, text

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
MAX_AGE_DAYS = 14

EVENT_WORDS = re.compile(
    r"\b(?:evento|festival|feira|workshop|meetup|curso|show|inscricoes|torneio|campeonato|hackathon|palestra|"
    r"exposicao|maratona|congresso|encontro|oficina|bootcamp|lancamento)\b"
)
CLICKBAIT = re.compile(
    r"\b(?:voce\s+nao\s+vai\s+acreditar|chocante|inacreditavel|bomba|urgente|milagre|segredo\s+revelado|"
    r"ganhe\s+dinheiro|renda\s+extra|clique|veja\s+o\s+que\s+aconteceu|nao\s+vai\s+acreditar)\b"
)

OSM = [
    (("calistenia", "academia", "musculacao", "treino", "fitness", "crossfit", "funcional"),
     [('leisure=fitness_centre', "academia"), ('leisure=fitness_station', "espaço de treino ao ar livre")]),
    (("corrida", "correr", "caminhada", "ciclismo", "bike", "bicicleta", "natureza", "trilha"),
     [('leisure=park', "parque"), ('shop=bicycle', "loja de bicicletas")]),
    (("natacao", "nadar", "piscina"), [('leisure=swimming_pool', "piscina")]),
    (("futebol", "pelada"), [('leisure=pitch;sport=soccer', "campo de futebol")]),
    (("skate",), [('sport=skateboard', "pista de skate")]),
    (("livro", "livros", "leitura", "ler", "literatura"), [('amenity=library', "biblioteca"), ('shop=books', "livraria")]),
    (("cinema", "filme", "filmes"), [('amenity=cinema', "cinema")]),
    (("cafe", "cafeteria"), [('amenity=cafe', "cafeteria")]),
    (("musica", "violao", "guitarra", "bateria", "show"),
     [('shop=musical_instrument', "loja de instrumentos"), ('amenity=music_venue', "casa de shows")]),
    (("programacao", "tecnologia", "python", "go", "golang", "ciberseguranca", "pentest", "dev", "software", "hacker"),
     [('office=coworking', "coworking"), ('amenity=coworking_space', "coworking"), ('shop=computer', "loja de informática")]),
    (("jogos", "games", "game", "videogame", "roblox"), [('shop=video_games', "loja de games"), ('leisure=amusement_arcade', "fliperama")]),
    (("fotografia", "foto"), [('shop=photo', "loja de fotografia")]),
    (("arte", "desenho", "pintura"), [('tourism=gallery', "galeria de arte"), ('shop=art', "loja de arte")]),
    (("culinaria", "cozinha", "cozinhar", "gastronomia"), [('shop=deli', "empório"), ('amenity=marketplace', "feira")]),
    (("idiomas", "ingles", "espanhol"), [('amenity=language_school', "escola de idiomas")]),
]


def _get_json(url, query, timeout=None):
    with httpx.Client(timeout=timeout or max(config.HTTP_TIMEOUT, 15), headers={"User-Agent": config.USER_AGENT}) as c:
        r = c.post(url, data={"data": query})
        r.raise_for_status()
        return r.json()


def uid_for(*parts):
    raw = "|".join(text.norm(p) for p in parts if p)
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


def parse_date(raw):
    if not raw:
        return None
    try:
        d = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    if d.tzinfo is not None:
        z = config.tz()
        d = (d.astimezone(z) if z else d.astimezone()).replace(tzinfo=None)
    return d


def age_days(raw, now=None):
    d = parse_date(raw)
    if not d:
        return None
    return max(0.0, ((now or config.now()) - d).total_seconds() / 86400)


def news_candidates(label, limit=5, now=None):
    items = research.news(label, 8)
    ranked = research.rank_news(label, items, limit) if items else []
    out = []
    for n in ranked:
        if not n.get("title"):
            continue
        out.append({
            "agent": "faisca", "kind": "novidade", "topic": label,
            "title": text.strip_outlets(n["title"], {n.get("source", "")}) or n["title"],
            "body": text.clip(text.strip_outlets(n.get("summary", ""), {n.get("source", "")}), 220),
            "url": n.get("link", ""), "source": n.get("source", ""), "date": n.get("date", ""),
            "age_days": age_days(n.get("date", ""), now),
        })
    return out


def local_candidates(label, city, limit=4, now=None):
    if not city:
        return []
    out = []
    for n in news_candidates(f"{label} {city}", limit * 2, now):
        folded = text.fold(n["title"])
        if EVENT_WORDS.search(folded) and text.norm(city).split()[0] in folded:
            n.update({"agent": "forja", "kind": "evento", "topic": label})
            out.append(n)
        if len(out) >= limit:
            break
    return out


def haversine(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def osm_filters(label):
    words = set(text.words(label))
    out = []
    for keys, filters in OSM:
        if words & set(keys) or any(k in text.norm(label) for k in keys if len(k) > 4):
            out.extend(filters)
    return out


def _pairs(f):
    return [tuple(p.split("=", 1)) for p in f.split(";")]


def _query(lat, lon, radius, filters):
    body = "".join(
        f"nwr(around:{radius},{lat},{lon})" + "".join(f'["{k}"="{v}"]' for k, v in _pairs(f)) + '["name"];'
        for f, _ in filters
    )
    return f"[out:json][timeout:15];({body});out center 40;"


def nearby_places(lat, lon, label, radius=3000, limit=3):
    filters = osm_filters(label)[:4]
    if not filters:
        return []
    try:
        data = _get_json(OVERPASS_URL, _query(lat, lon, radius, filters))
    except Exception:
        return []
    pairs = [(f, n, _pairs(f)) for f, n in filters]
    found, seen = [], set()
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        name = tags.get("name")
        la = el.get("lat") or (el.get("center") or {}).get("lat")
        lo = el.get("lon") or (el.get("center") or {}).get("lon")
        if not name or la is None or lo is None or text.norm(name) in seen:
            continue
        kind = next((n for _, n, kv in pairs if all(tags.get(k) == v for k, v in kv)), None)
        if kind is None:
            continue
        seen.add(text.norm(name))
        found.append({"name": name, "lat": la, "lon": lo, "distance": round(haversine(lat, lon, la, lo)), "kind": kind})
    return sorted(found, key=lambda p: p["distance"])[:limit]


def place_candidates(snapshot, label, radius=3000, limit=2):
    out = []
    for p in nearby_places(snapshot["lat"], snapshot["lon"], label, radius, limit):
        km = p["distance"] / 1000
        dist = f"{p['distance']} m" if p["distance"] < 1000 else f"{km:.1f} km".replace(".", ",")
        out.append({
            "agent": "forja", "kind": "oportunidade", "topic": label,
            "title": f"{p['name']} ({p['kind']}), a ~{dist}",
            "body": f"Fica perto de você e combina com o seu interesse em {label}.",
            "url": f"https://www.openstreetmap.org/?mlat={p['lat']}&mlon={p['lon']}#map=17/{p['lat']}/{p['lon']}",
            "source": "OpenStreetMap", "date": "", "age_days": None, "distance": p["distance"],
        })
    return out


OUTDOOR = ("corrida", "correr", "caminhada", "ciclismo", "bike", "futebol", "skate", "natureza", "trilha", "calistenia", "surf", "fotografia")


def weather_candidate(snapshot, labels):
    loc = {"name": snapshot["name"], "lat": snapshot["lat"], "lon": snapshot["lon"]}
    w = context.weather(loc)
    if not w:
        return None
    outdoor = next((l for l in labels if any(k in text.norm(l) for k in OUTDOOR)), None)
    if not outdoor:
        return None
    rain = w.get("rain")
    if rain is not None and rain >= 60:
        return {
            "agent": "forja", "kind": "dica", "topic": outdoor,
            "title": f"Chuva provável hoje ({rain}%): treino/atividade de {outdoor} melhor em local coberto",
            "body": context.weather_text(w), "url": "", "source": "Open-Meteo", "date": "", "age_days": 0.0,
        }
    if rain is not None and rain <= 20 and 18 <= w["temp"] <= 31:
        return {
            "agent": "forja", "kind": "dica", "topic": outdoor,
            "title": f"Tempo bom hoje em {snapshot['name'].split(',')[0]}: dia bom pra {outdoor}",
            "body": context.weather_text(w), "url": "", "source": "Open-Meteo", "date": "", "age_days": 0.0,
        }
    return None


def goal_topic(label):
    m = re.match(r"^(?:aprender|dominar|estudar|entender|conhecer)\s+(?P<t>.{2,50})$", text.fold(label))
    if not m:
        return None
    orig = label.split(None, 1)
    return orig[1].strip() if len(orig) > 1 else None
