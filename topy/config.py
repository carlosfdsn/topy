import os
from datetime import datetime
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("TOPY_DATA", str(Path.home() / ".topy")))
DB_PATH = Path(os.environ.get("TOPY_DB", str(DATA_DIR / "topy.db")))
ZIP_DIR = Path(os.environ.get("TOPY_ZIPS", str(DATA_DIR / "zips")))
GRAPH_DIR = Path(os.environ.get("TOPY_GRAPHS", str(DATA_DIR / "graphs")))
TZ_NAME = os.environ.get("TOPY_TZ", "America/Fortaleza")
DEFAULT_CITY = os.environ.get("TOPY_CITY", "Fortaleza")
DEFAULT_LAT = float(os.environ.get("TOPY_LAT", "-3.7172"))
DEFAULT_LON = float(os.environ.get("TOPY_LON", "-38.5434"))
HTTP_TIMEOUT = float(os.environ.get("TOPY_HTTP_TIMEOUT", "8"))
USER_AGENT = "Topy/0.1 (assistente local)"
SCHEDULER = os.environ.get("TOPY_SCHEDULER", "1") == "1"
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "[::1]", "testserver"}
DEFAULT_FEEDS = [
    "https://g1.globo.com/rss/g1/tecnologia/",
    "https://tecnoblog.net/feed/",
]


def tz():
    if ZoneInfo is None:
        return None
    try:
        return ZoneInfo(TZ_NAME)
    except Exception:
        return None


def now():
    z = tz()
    return (datetime.now(z) if z else datetime.now()).replace(tzinfo=None)
