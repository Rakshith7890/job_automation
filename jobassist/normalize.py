"""Cleans up text, addresses, dates and places so postings can be compared."""
from __future__ import annotations

import html
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit

from bs4 import BeautifulSoup

from .models import Job

BLOCK = ["p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "br"]


def html_to_text(raw: str) -> str:
    """Plain text with one line per block. Also handles HTML that arrives escaped."""
    if not raw:
        return ""
    if "&lt;" in raw and "<" not in raw:
        raw = html.unescape(raw)
    if "<" in raw:
        soup = BeautifulSoup(raw, "html.parser")
        for t in soup(["script", "style", "noscript"]):
            t.decompose()
        for t in soup.find_all(BLOCK):
            t.insert_before("\n- " if t.name == "li" else "\n")
            t.insert_after("\n")
        raw = soup.get_text()
    raw = html.unescape(raw).replace("\xa0", " ").replace("\u200b", "")
    lines = (re.sub(r"[ \t]+", " ", x).strip() for x in raw.splitlines())
    out: list[str] = []
    for x in lines:
        if out and out[-1] == "-" and x:  # <li><p>text</p></li>
            out[-1] = f"- {x}"
        elif x:
            out.append(x)
    return "\n".join(x for x in out if x != "-")


KEEP_PARAMS = {"gh_jid", "jobid", "job_id", "id", "req", "reqid", "jid", "token", "lever-origin-id"}


def clean_url(url: str) -> str:
    """The same posting reached through different links gives the same address."""
    p = urlsplit(url.strip())
    host = (p.hostname or "").removeprefix("www.")
    path = re.sub(r"/(apply|application)/?$", "", p.path.rstrip("/")) or "/"
    query = urlencode(sorted((k.lower(), v) for k, v in parse_qsl(p.query) if k.lower() in KEEP_PARAMS))
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    return f"{host}{port}{path}" + (f"?{query}" if query else "")


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9+#]+", " ", s).strip()


def norm_company(s: str) -> str:
    return re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|plc|gmbh|technologies|the)\b", "", slug(s)).strip() or slug(s)


def norm_title(s: str) -> str:
    s = re.sub(r"\((?:remote|hybrid|on-?site|usa?|m/f/d|all genders)[^)]*\)", "", s, flags=re.I)
    s = re.sub(r"\s[-–|]\s*(remote|hybrid|us|usa|united states)\s*$", "", s, flags=re.I)
    return slug(s)


def job_keys(j: Job) -> list[str]:
    """Identity keys. Two postings are the same job when they share any one of them."""
    keys = [f"url|{clean_url(j.url)}"]
    c = norm_company(j.company)
    if j.requisition_id:
        keys.append(f"req|{c}|{slug(j.requisition_id)}")
    return keys


def same_posting(a: Job, b: Job) -> bool:
    """Decides on titles and places when addresses and requisition numbers did not settle it."""
    if norm_company(a.company) != norm_company(b.company) or norm_title(a.title) != norm_title(b.title):
        return False
    if a.requisition_id and b.requisition_id:
        # Two different numbers from one source are two openings.
        return slug(a.requisition_id) == slug(b.requisition_id)
    la, lb = slug(a.location), slug(b.location)
    if la == lb:
        return a.source != b.source or not (a.source_id and b.source_id)
    # A job board often shortens the place that the company's own page gives.
    return a.source != b.source and (not la or not lb or la in lb or lb in la or "remote" in la and "remote" in lb)


def parse_date(v, now: datetime | None = None) -> datetime | None:
    """Reads ISO dates, epoch seconds or milliseconds, 'December 3, 2026' and 'Posted 3 Days Ago'."""
    now = now or datetime.now(timezone.utc)
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        v = v / 1000 if v > 1e11 else v
        return datetime.fromtimestamp(v, timezone.utc)
    s = str(v).strip()
    if s.isdigit() and len(s) >= 10:
        return parse_date(int(s), now)
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for f in ("%B %d, %Y", "%b %d, %Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(re.sub(r"\s+", " ", s), f).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    low = s.lower()
    if "today" in low or "just posted" in low:
        return now
    if "yesterday" in low:
        return now - timedelta(days=1)
    if m := re.search(r"(\d+)(\+?)\s*(hour|day|week|month)", low):
        n = int(m[1]) + (1 if m[2] else 0)
        return now - timedelta(hours=n * {"hour": 1, "day": 24, "week": 168, "month": 720}[m[3]])
    return None


STATES = dict(zip(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split(),
    "alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|district of columbia".split("|")))
US_CITIES = "san francisco|los angeles|new york city|nyc|seattle|austin|boston|chicago|denver|atlanta|dallas|houston|palo alto|mountain view|san jose|san diego|sunnyvale|menlo park|bay area|miami|philadelphia|pittsburgh|phoenix|portland|brooklyn|santa clara|bellevue|redmond|washington dc"
FOREIGN = "canada|toronto|vancouver|montreal|ontario|quebec|united kingdom|uk|england|london|ireland|dublin|germany|berlin|munich|hamburg|frankfurt|france|paris|spain|madrid|barcelona|portugal|lisbon|italy|netherlands|amsterdam|belgium|switzerland|zurich|austria|vienna|sweden|stockholm|norway|denmark|finland|poland|warsaw|krakow|romania|czech|hungary|greece|turkey|israel|tel aviv|uae|dubai|saudi|india|bangalore|bengaluru|hyderabad|mumbai|pune|delhi|gurgaon|chennai|singapore|japan|tokyo|korea|seoul|china|beijing|shanghai|shenzhen|hong kong|taiwan|taipei|australia|sydney|melbourne|new zealand|brazil|sao paulo|mexico|argentina|colombia|chile|philippines|manila|vietnam|indonesia|malaysia|thailand|pakistan|egypt|nigeria|kenya|south africa|europe|emea|apac|latam|eu|asia|africa|oceania|bristol|manchester|edinburgh|scotland|wales|luxembourg|estonia|lithuania|latvia|ukraine|serbia|croatia|bulgaria|slovakia|hungarian|qatar|bangladesh|sri lanka|peru|costa rica|uruguay|zagreb|bucharest|prague|budapest|oslo|copenhagen|helsinki|milan|rome|cologne|stuttgart|dusseldorf|osaka|noida|kolkata|nederland|utrecht|lausanne|geneva|kuwait"


def in_us(location: str) -> bool | None:
    """True or False when the place says so, None when it does not (such as plain "Remote")."""
    if not location.strip():
        return None
    s = f" {slug(location)} "
    if re.search(r" (united states|usa|us|u s|u s a|americas|north america|worldwide|anywhere) ", s):
        return True
    foreign = re.search(rf" ({FOREIGN}) ", s.replace(" new mexico ", " "))
    if not foreign and re.search(rf" ({US_CITIES}|{'|'.join(STATES.values())}) ", s):
        return True
    parts = [p.strip() for p in re.split(r"[;,|/()•]| - ", location)]
    if not foreign and any(p.split()[0] in STATES for p in parts if p and p.split()):
        return True
    if foreign:
        # "New York or London": open to the US as long as one listed place is.
        others = [p for p in re.split(r"[;|/•]| or | and ", location) if p.strip()]
        return any(in_us(p) for p in others) if len(others) > 1 else False
    return None


def workplace_of(*texts: str) -> str:
    s = " ".join(texts).lower()
    if "hybrid" in s:
        return "hybrid"
    if re.search(r"\bremote\b", s):
        return "remote"
    if re.search(r"\bon-?\s?site\b|\bin-office\b|\bin office\b", s):
        return "on-site"
    return ""


def employment_type(s: str) -> str:
    low = re.sub(r"[_\s-]+", " ", str(s or "").lower())
    for name, pat in {"internship": r"intern", "contract": r"contract|temporary|temp\b|freelance",
                      "part-time": r"part ?time", "full-time": r"full ?time|permanent|regular"}.items():
        if re.search(pat, low):
            return name
    return ""


_MONEY = re.compile(r"(US|CA|A|C)?\$\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s?([kK])?(?:\s*(?:USD)?\s*(?:-|–|—|to)\s*(?:US)?\$?\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s?([kK])?)?")


def parse_salary(text: str) -> tuple[float, float, str, str] | None:
    """Finds a pay range written in dollars. Ignores amounts that cannot be pay, such as funding."""
    for m in _MONEY.finditer(text or ""):
        if m[1] in ("CA", "A", "C") or not m[4] or re.match(r"\s*(million|billion|[MB]\b)", text[m.end():]):
            continue
        lo, hi = float(m[2].replace(",", "")), float(m[4].replace(",", ""))
        lo *= 1000 if m[3] or (m[5] and lo < 1000) else 1
        hi *= 1000 if m[5] else 1
        if 20_000 <= lo <= hi <= 2_000_000:
            return lo, hi, "USD", "year"
        if 10 <= lo <= hi <= 500 and re.match(r"[^.\n]{0,20}(hour|hr)", text[m.end():], re.I):
            return lo, hi, "USD", "hour"
    return None
