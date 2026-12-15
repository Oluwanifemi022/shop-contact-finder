"""Shop Contact Finder - hybrid (OpenStreetMap + Google Places) business email finder.

Pick countries and cities from dropdowns, enter a search tag, and the app visits
public business websites (respecting robots.txt) and collects published emails,
with a focus on Gmail addresses.
"""
import math
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.robotparser import RobotFileParser

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup

# ----------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------
UA = "ShopContactFinder/1.0 (+https://github.com/Oluwanifemi022/shop-contact-finder)"
HEADERS = {"User-Agent": UA, "Accept-Language": "en,de;q=0.7,fr;q=0.6,es;q=0.5,*;q=0.3"}
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}

# Country -> (country code, [(city, lat, lon), ...])
COUNTRIES = {
    "United States": ("us", [
        ("New York", 40.7128, -74.0060), ("Los Angeles", 34.0522, -118.2437),
        ("Chicago", 41.8781, -87.6298), ("Houston", 29.7604, -95.3698),
        ("Phoenix", 33.4484, -112.0740), ("Philadelphia", 39.9526, -75.1652),
        ("San Antonio", 29.4241, -98.4936), ("San Diego", 32.7157, -117.1611),
        ("Dallas", 32.7767, -96.7970), ("San Jose", 37.3382, -121.8863),
        ("Austin", 30.2672, -97.7431), ("Jacksonville", 30.3322, -81.6557),
        ("San Francisco", 37.7749, -122.4194), ("Seattle", 47.6062, -122.3321),
        ("Denver", 39.7392, -104.9903), ("Boston", 42.3601, -71.0589),
        ("Atlanta", 33.7490, -84.3880), ("Miami", 25.7617, -80.1918),
        ("Las Vegas", 36.1699, -115.1398), ("Portland", 45.5152, -122.6784),
        ("Detroit", 42.3314, -83.0458), ("Minneapolis", 44.9778, -93.2650),
        ("Washington DC", 38.9072, -77.0369), ("Nashville", 36.1627, -86.7816),
        ("Charlotte", 35.2271, -80.8431),
    ]),
    "United Kingdom": ("gb", [
        ("London", 51.5074, -0.1278), ("Birmingham", 52.4862, -1.8904),
        ("Manchester", 53.4808, -2.2426), ("Glasgow", 55.8642, -4.2518),
        ("Leeds", 53.8008, -1.5491), ("Liverpool", 53.4084, -2.9916),
        ("Bristol", 51.4545, -2.5879), ("Sheffield", 53.3811, -1.4701),
        ("Edinburgh", 55.9533, -3.1883), ("Cardiff", 51.4816, -3.1791),
        ("Newcastle", 54.9783, -1.6178), ("Nottingham", 52.9548, -1.1581),
        ("Belfast", 54.5973, -5.9301), ("Leicester", 52.6369, -1.1398),
        ("Southampton", 50.9097, -1.4044),
    ]),
    "Germany": ("de", [
        ("Berlin", 52.5200, 13.4050), ("Hamburg", 53.5511, 9.9937),
        ("Munich", 48.1351, 11.5820), ("Cologne", 50.9375, 6.9603),
        ("Frankfurt", 50.1109, 8.6821), ("Stuttgart", 48.7758, 9.1829),
        ("Düsseldorf", 51.2277, 6.7735), ("Leipzig", 51.3397, 12.3731),
        ("Dortmund", 51.5136, 7.4653), ("Essen", 51.4556, 7.0116),
        ("Bremen", 53.0793, 8.8017), ("Dresden", 51.0504, 13.7373),
        ("Hannover", 52.3759, 9.7320), ("Nuremberg", 49.4521, 11.0767),
    ]),
    "France": ("fr", [
        ("Paris", 48.8566, 2.3522), ("Marseille", 43.2965, 5.3698),
        ("Lyon", 45.7640, 4.8357), ("Toulouse", 43.6047, 1.4442),
        ("Nice", 43.7102, 7.2620), ("Nantes", 47.2184, -1.5536),
        ("Strasbourg", 48.5734, 7.7521), ("Montpellier", 43.6108, 3.8767),
        ("Bordeaux", 44.8378, -0.5792), ("Lille", 50.6292, 3.0573),
        ("Rennes", 48.1173, -1.6778),
    ]),
    "Spain": ("es", [
        ("Madrid", 40.4168, -3.7038), ("Barcelona", 41.3874, 2.1686),
        ("Valencia", 39.4699, -0.3763), ("Seville", 37.3891, -5.9845),
        ("Zaragoza", 41.6488, -0.8891), ("Málaga", 36.7213, -4.4214),
        ("Bilbao", 43.2630, -2.9350), ("Palma", 39.5696, 2.6502),
    ]),
    "Italy": ("it", [
        ("Rome", 41.9028, 12.4964), ("Milan", 45.4642, 9.1900),
        ("Naples", 40.8518, 14.2681), ("Turin", 45.0703, 7.6869),
        ("Palermo", 38.1157, 13.3615), ("Genoa", 44.4056, 8.9463),
        ("Bologna", 44.4949, 11.3426), ("Florence", 43.7696, 11.2558),
        ("Venice", 45.4408, 12.3155), ("Verona", 45.4384, 10.9916),
    ]),
    "Netherlands": ("nl", [
        ("Amsterdam", 52.3676, 4.9041), ("Rotterdam", 51.9244, 4.4777),
        ("The Hague", 52.0705, 4.3007), ("Utrecht", 52.0907, 5.1214),
        ("Eindhoven", 51.4416, 5.4697), ("Groningen", 53.2194, 6.5665),
    ]),
    "Belgium": ("be", [
        ("Brussels", 50.8503, 4.3517), ("Antwerp", 51.2194, 4.4025),
        ("Ghent", 51.0543, 3.7174), ("Liège", 50.6326, 5.5797),
    ]),
    "Switzerland": ("ch", [
        ("Zurich", 47.3769, 8.5417), ("Geneva", 46.2044, 6.1432),
        ("Basel", 47.5596, 7.5886), ("Bern", 46.9480, 7.4474),
        ("Lausanne", 46.5197, 6.6323),
    ]),
    "Austria": ("at", [
        ("Vienna", 48.2082, 16.3738), ("Graz", 47.0707, 15.4395),
        ("Linz", 48.3069, 14.2858), ("Salzburg", 47.8095, 13.0550),
        ("Innsbruck", 47.2692, 11.4041),
    ]),
    "Ireland": ("ie", [
        ("Dublin", 53.3498, -6.2603), ("Cork", 51.8985, -8.4756),
        ("Galway", 53.2707, -9.0568), ("Limerick", 52.6638, -8.6267),
    ]),
    "Portugal": ("pt", [
        ("Lisbon", 38.7223, -9.1393), ("Porto", 41.1579, -8.6291),
        ("Braga", 41.5454, -8.4265), ("Coimbra", 40.2033, -8.4103),
    ]),
    "Poland": ("pl", [
        ("Warsaw", 52.2297, 21.0122), ("Kraków", 50.0647, 19.9450),
        ("Łódź", 51.7592, 19.4560), ("Wrocław", 51.1079, 17.0385),
        ("Poznań", 52.4064, 16.9252), ("Gdańsk", 54.3520, 18.6466),
    ]),
    "Sweden": ("se", [
        ("Stockholm", 59.3293, 18.0686), ("Gothenburg", 57.7089, 11.9746),
        ("Malmö", 55.6050, 13.0038), ("Uppsala", 59.8586, 17.6389),
    ]),
    "Denmark": ("dk", [
        ("Copenhagen", 55.6761, 12.5683), ("Aarhus", 56.1629, 10.2039),
        ("Odense", 55.4038, 10.4024),
    ]),
    "Norway": ("no", [
        ("Oslo", 59.9139, 10.7522), ("Bergen", 60.3913, 5.3221),
        ("Trondheim", 63.4305, 10.3951),
    ]),
    "Canada": ("ca", [
        ("Toronto", 43.6532, -79.3832), ("Montreal", 45.5017, -73.5673),
        ("Vancouver", 49.2827, -123.1207), ("Calgary", 51.0447, -114.0719),
        ("Edmonton", 53.5461, -113.4938), ("Ottawa", 45.4215, -75.6972),
        ("Winnipeg", 49.8951, -97.1384), ("Quebec City", 46.8139, -71.2080),
    ]),
    "Australia": ("au", [
        ("Sydney", -33.8688, 151.2093), ("Melbourne", -37.8136, 144.9631),
        ("Brisbane", -27.4698, 153.0251), ("Perth", -31.9505, 115.8605),
        ("Adelaide", -34.9285, 138.6007), ("Canberra", -35.2809, 149.1300),
        ("Gold Coast", -28.0167, 153.4000),
    ]),
    "Japan": ("jp", [
        ("Tokyo", 35.6762, 139.6503), ("Osaka", 34.6937, 135.5023),
        ("Nagoya", 35.1815, 136.9066), ("Yokohama", 35.4437, 139.6380),
        ("Fukuoka", 33.5904, 130.4017), ("Sapporo", 43.0618, 141.3545),
    ]),
    "Brazil": ("br", [
        ("São Paulo", -23.5505, -46.6333), ("Rio de Janeiro", -22.9068, -43.1729),
        ("Brasília", -15.7975, -47.8919), ("Belo Horizonte", -19.9167, -43.9345),
        ("Curitiba", -25.4284, -49.2733), ("Porto Alegre", -30.0346, -51.2177),
    ]),
    "Mexico": ("mx", [
        ("Mexico City", 19.4326, -99.1332), ("Guadalajara", 20.6597, -103.3496),
        ("Monterrey", 25.6866, -100.3161), ("Puebla", 19.0414, -98.2063),
        ("Tijuana", 32.5149, -117.0382),
    ]),
}

# Extra search words per language, added to your tag (e.g. "3D printing Händler")
LANG_WORDS = {
    "de": ["Shop", "Service", "Händler", "Dienstleister"],
    "fr": ["boutique", "service", "magasin", "prestataire"],
    "es": ["tienda", "servicio", "proveedor"],
    "it": ["negozio", "servizio", "fornitore"],
    "nl": ["winkel", "service", "leverancier"],
    "pt": ["loja", "serviço", "fornecedor"],
}
CC_TO_LANG = {
    "de": "de", "at": "de", "ch": "de", "fr": "fr", "be": "fr", "es": "es",
    "mx": "es", "it": "it", "nl": "nl", "pt": "pt", "br": "pt",
}
STOP_WORDS = {
    "shop", "shops", "store", "stores", "service", "services", "supplier",
    "suppliers", "company", "companies", "near", "me", "in", "and", "the", "of",
}

CONTACT_HINTS = (
    "contact", "kontakt", "impressum", "imprint", "about", "ueber", "uber",
    "contacto", "contatti", "contatto", "mentions", "legal", "nous-contacter",
    "aviso-legal", "over-ons", "contato", "sobre",
)
FALLBACK_PATHS = ("/contact", "/contact-us", "/kontakt", "/impressum", "/contacto", "/contatti")

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
BAD_TLDS = {"png", "jpg", "jpeg", "gif", "svg", "webp", "css", "js", "woff", "woff2", "ico", "pdf", "avif"}
BAD_DOMAIN_PARTS = (
    "sentry", "wixpress", "example.", "domain.", "yourdomain", "email.com",
    "godaddy", "schema.org", "yoursite", "mysite", "test.com",
)
GENERIC_LOCALS = {
    "info", "contact", "hello", "hi", "sales", "office", "support", "admin",
    "mail", "enquiries", "enquiry", "service", "shop", "kontakt", "contacto",
    "contato", "bonjour", "team", "orders", "booking", "post",
}
CITY_TYPES = {
    "city", "town", "village", "suburb", "municipality", "borough",
    "city_district", "quarter", "neighbourhood", "hamlet",
}

_robots_cache = {}
_robots_lock = threading.Lock()


# ----------------------------------------------------------------------------
# Location handling
# ----------------------------------------------------------------------------
def bbox_km(lat, lon, km):
    """Bounding box (south, north, west, east) of ~km radius around a point."""
    dlat = km / 111.0
    dlon = km / (111.0 * max(math.cos(math.radians(lat)), 0.2))
    return (lat - dlat, lat + dlat, lon - dlon, lon + dlon)


def geocode(query):
    r = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "jsonv2", "limit": 1, "addressdetails": 1},
        headers=HEADERS,
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    return data[0] if data else None


def custom_area(place, km):
    """Look up a custom city/place typed by the user."""
    loc = geocode(place)
    if not loc:
        return None
    cc = (loc.get("address") or {}).get("country_code", "")
    return {"name": place, "bbox": bbox_km(float(loc["lat"]), float(loc["lon"]), km), "cc": cc}


def overpass(query, retries=2):
    last = "unknown error"
    for attempt in range(retries):
        for url in OVERPASS_URLS:
            try:
                r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=150)
                if r.status_code == 200:
                    try:
                        data = r.json()
                    except ValueError:
                        last = "server busy or query timed out"
                        continue
                    if data.get("remark") and not data.get("elements"):
                        last = data["remark"][:120]
                        continue
                    return data
                last = f"HTTP {r.status_code}"
            except requests.RequestException as e:
                last = str(e)[:120]
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"Overpass failed: {last}")


# ----------------------------------------------------------------------------
# Business sources
# ----------------------------------------------------------------------------
def build_queries(tag, cc, extra_terms, max_queries):
    qs = [tag]
    low = tag.lower()
    if "shop" not in low and "store" not in low:
        qs.append(f"{tag} shop")
    if "service" not in low:
        qs.append(f"{tag} service")
    for w in LANG_WORDS.get(CC_TO_LANG.get(cc, ""), []):
        if w.lower() not in low:
            qs.append(f"{tag} {w}")
    qs.extend(extra_terms)
    seen, out = set(), []
    for q in qs:
        if q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out[:max_queries]


def osm_businesses(tag, bbox):
    words = [w for w in re.findall(r"\w+", tag.lower()) if w not in STOP_WORDS and len(w) > 1]
    if not words:
        words = re.findall(r"\w+", tag.lower())
    pats = sorted({w[:-1] if len(w) > 4 and w.endswith("s") else w for w in words})
    regex = "|".join(pats)
    s, n, w, e = bbox
    q = f'[out:json][timeout:60];nwr["name"~"{regex}",i]({s},{w},{n},{e});out tags center 300;'
    out = []
    for el in overpass(q).get("elements", []):
        t = el.get("tags", {})
        website = t.get("website") or t.get("contact:website") or t.get("url") or ""
        email_raw = t.get("email") or t.get("contact:email") or ""
        emails = {x.strip().lower() for x in re.split(r"[;,]", email_raw) if "@" in x}
        if not website and not emails:
            continue
        addr = " ".join(
            x for x in [
                t.get("addr:street", ""), t.get("addr:housenumber", ""),
                t.get("addr:postcode", ""), t.get("addr:city", ""),
            ] if x
        )
        out.append({
            "name": t.get("name", ""),
            "address": addr,
            "phone": t.get("phone") or t.get("contact:phone") or "",
            "website": website,
            "emails": emails,
            "source": "OpenStreetMap",
        })
    return out


def tiles(bbox, n):
    """Split a bounding box (south, north, west, east) into an n x n grid."""
    s, nn, w, e = bbox
    out = []
    for i in range(n):
        for j in range(n):
            out.append((
                s + (nn - s) * i / n, s + (nn - s) * (i + 1) / n,
                w + (e - w) * j / n, w + (e - w) * (j + 1) / n,
            ))
    return out


def google_businesses(query, api_key, rect=None, max_pages=3, counter=None, cap=None):
    out, token = [], None
    for _ in range(max_pages):
        if counter is not None and cap is not None and counter["n"] >= cap:
            break
        body = {"textQuery": query, "pageSize": 20}
        if rect:
            s, n, w, e = rect
            body["locationRestriction"] = {"rectangle": {
                "low": {"latitude": s, "longitude": w},
                "high": {"latitude": n, "longitude": e},
            }}
        if token:
            body["pageToken"] = token
        r = requests.post(
            "https://places.googleapis.com/v1/places:searchText",
            json=body,
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": api_key,
                "X-Goog-FieldMask": (
                    "places.displayName,places.formattedAddress,places.websiteUri,"
                    "places.nationalPhoneNumber,nextPageToken"
                ),
            },
            timeout=30,
        )
        if counter is not None:
            counter["n"] += 1
        if r.status_code != 200:
            raise RuntimeError(f"Google Places error {r.status_code}: {r.text[:200]}")
        data = r.json()
        for p in data.get("places", []):
            out.append({
                "name": (p.get("displayName") or {}).get("text", ""),
                "address": p.get("formattedAddress", ""),
                "phone": p.get("nationalPhoneNumber", ""),
                "website": p.get("websiteUri", ""),
                "emails": set(),
                "source": "Google Places",
            })
        token = data.get("nextPageToken")
        if not token:
            break
        time.sleep(1.5)
    return out


# ----------------------------------------------------------------------------
# Email extraction
# ----------------------------------------------------------------------------
def is_gmail(email):
    return email.split("@")[-1].lower() in GMAIL_DOMAINS


def valid_email(e):
    if len(e) > 80 or e.count("@") != 1:
        return False
    local, domain = e.split("@")
    tld = domain.rsplit(".", 1)[-1]
    if tld in BAD_TLDS or any(b in domain for b in BAD_DOMAIN_PARTS):
        return False
    return bool(local) and not local.startswith(".")


def decode_cf(h):
    try:
        r = int(h[:2], 16)
        return "".join(chr(int(h[i:i + 2], 16) ^ r) for i in range(2, len(h), 2))
    except ValueError:
        return ""


def deobfuscate(text):
    text = re.sub(r"\s*[\[\(\{]\s*(?:at|AT|@)\s*[\]\)\}]\s*", "@", text)
    text = re.sub(r"\s*[\[\(\{]\s*(?:dot|DOT)\s*[\]\)\}]\s*", ".", text)
    return text


def extract_emails(html):
    found = set()
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            addr = urllib.parse.unquote(href[7:]).split("?")[0]
            found.update(EMAIL_RE.findall(addr))
    for el in soup.select("[data-cfemail]"):
        dec = decode_cf(el.get("data-cfemail", ""))
        if "@" in dec:
            found.add(dec)
    text = deobfuscate(soup.get_text(" "))
    found.update(EMAIL_RE.findall(text))
    found.update(EMAIL_RE.findall(html))
    cleaned = {e.lower().strip(".") for e in found}
    return {e for e in cleaned if valid_email(e)}


def robots_allowed(url):
    p = urllib.parse.urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    with _robots_lock:
        rp = _robots_cache.get(base)
    if rp is None:
        rp = RobotFileParser()
        try:
            r = requests.get(base + "/robots.txt", headers=HEADERS, timeout=8)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except requests.RequestException:
            rp.parse([])
        with _robots_lock:
            _robots_cache[base] = rp
    return rp.can_fetch(UA, url)


def get_page(url, respect_robots):
    try:
        if respect_robots and not robots_allowed(url):
            return ""
        r = requests.get(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if r.status_code != 200 or "html" not in r.headers.get("Content-Type", "").lower():
            return ""
        return r.text[:1_500_000]
    except requests.RequestException:
        return ""


def normalize_url(u):
    u = (u or "").strip()
    if not u:
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    return u


def scan_site(website, delay, respect_robots, gmail_only):
    url = normalize_url(website)
    if not url:
        return set()
    html = get_page(url, respect_robots)
    emails = extract_emails(html) if html else set()

    def done():
        return bool(emails) and (not gmail_only or any(is_gmail(e) for e in emails))

    if done():
        return emails

    host = urllib.parse.urlparse(url).netloc
    candidates = []
    if html:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            label = (a.get_text(" ") + " " + a["href"]).lower()
            if any(h in label for h in CONTACT_HINTS):
                full = urllib.parse.urljoin(url, a["href"]).split("#")[0]
                if urllib.parse.urlparse(full).netloc == host and full not in candidates and full != url:
                    candidates.append(full)
    base = f"{urllib.parse.urlparse(url).scheme}://{host}"
    if len(candidates) < 4:
        for pth in FALLBACK_PATHS:
            if base + pth not in candidates:
                candidates.append(base + pth)

    for page in candidates[:7]:
        time.sleep(delay)
        h = get_page(page, respect_robots)
        if h:
            emails |= extract_emails(h)
        if done():
            break
    return emails


def email_type(e):
    return "generic" if e.split("@")[0] in GENERIC_LOCALS else "personal-style"


def biz_key(b):
    dom = urllib.parse.urlparse(normalize_url(b["website"])).netloc.lower().replace("www.", "")
    return dom or (b["name"].lower() + b["address"].lower())


def get_secret(name):
    try:
        return st.secrets.get(name, "")
    except Exception:  # noqa: BLE001
        return ""


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------
st.set_page_config(page_title="Shop Contact Finder", layout="wide")
st.title("Shop Contact Finder")
st.caption("Hybrid search (OpenStreetMap + Google Places) that collects publicly listed business emails, focused on Gmail.")

S = st.session_state
S.setdefault("rows", [])
S.setdefault("seen", set())          # businesses already scanned (persists across runs)
S.setdefault("emails_seen", set())   # unique emails collected (persists across runs)
S.setdefault("scanned", 0)
S.setdefault("g_calls", 0)

with st.sidebar:
    st.header("Settings")
    use_osm = st.checkbox("Use OpenStreetMap (free)", value=True)
    use_google = st.checkbox("Use Google Places (needs API key)", value=True)
    api_key = ""
    if use_google:
        api_key = get_secret("GOOGLE_API_KEY")
        if not api_key:
            api_key = st.text_input("Google API key", type="password")
    gmail_only = st.checkbox(
        "Gmail addresses only", value=True,
        help="Untick to collect every email found. Typically only 10-20% of business sites publish a Gmail address.",
    )
    target = st.number_input("Target number of emails (stops when reached)", 10, 5000, 300, step=50)
    st.markdown("**Coverage**")
    radius_km = st.slider("City search radius (km)", 3, 40, 15)
    grid = st.select_slider(
        "Map tiles per city (more tiles = more businesses found)",
        options=[1, 2, 3, 4], value=3, format_func=lambda x: f"{x}x{x} = {x * x} tiles",
    )
    max_queries = st.slider("Search variants per tile (Google)", 1, 8, 3)
    st.markdown("**Limits**")
    max_google = st.number_input(
        "Max Google requests per run", 10, 5000, 300, step=50,
        help="Each request costs money after your free monthly allowance. Check current pricing in Google Cloud.",
    )
    max_sites = st.slider("Max websites to scan per run", 100, 10000, 3000, step=100)
    st.markdown("**Speed**")
    workers = st.slider("Parallel site scans", 1, 24, 16)
    delay = st.slider("Delay between pages on one site (s)", 0.0, 5.0, 0.5, step=0.5)
    respect_robots = st.checkbox("Respect robots.txt", value=True)
    with st.expander("Legal notes"):
        st.markdown(
            "- **EU/UK (GDPR, PECR):** personal addresses (including many Gmail "
            "addresses of sole traders) count as personal data. Have a lawful basis, "
            "identify yourself and offer an opt-out. Germany is especially strict.\n"
            "- **US (CAN-SPAM):** B2B cold email is allowed with a physical address, "
            "an unsubscribe link and no misleading headers.\n"
            "- Only publicly listed addresses are collected. You are responsible for how you use them."
        )

tag = st.text_input("Search tag", placeholder="3D printing shop")
extra = st.text_input("Extra search terms (optional, comma-separated)", placeholder="3D-Druck Service, impression 3D")

st.subheader("Where to search")
selected_countries = st.multiselect("Countries", list(COUNTRIES), default=[])

selected = []  # (country, cc, city, lat, lon)
for country in selected_countries:
    cc, cities = COUNTRIES[country]
    names = [c[0] for c in cities]
    all_box = st.checkbox(f"Select all {country} cities", key=f"all_{country}")
    chosen = st.multiselect(
        f"Cities in {country}", names,
        default=names if all_box else names[:1],
        key=f"cities_{country}_{all_box}",
    )
    for c in cities:
        if c[0] in chosen:
            selected.append((country, cc, c[0], c[1], c[2]))

custom = st.text_input(
    "Or add other places (optional)",
    placeholder="Leeds, UK; Girona, Spain",
    help="Separate places with a semicolon.",
)
custom_places = [p.strip() for p in custom.split(";") if p.strip()]
total_areas = len(selected) + len(custom_places)
if total_areas:
    st.caption(
        f"{total_areas} location(s) selected. Rough Google usage if every query runs fully: "
        f"up to {total_areas * grid * grid * max_queries * 3} requests (capped by your run limit)."
    )

c1, c2 = st.columns([1, 1])
start = c1.button("Start search", type="primary", disabled=not (tag and total_areas))
if c2.button("Clear results"):
    S["rows"], S["seen"], S["emails_seen"] = [], set(), set()
    S["scanned"], S["g_calls"] = 0, 0

stats_slot = st.empty()
table_slot = st.empty()


def show_stats():
    stats_slot.info(
        f"Emails collected: **{len(S['emails_seen'])}** / target {int(target)}  |  "
        f"Websites scanned this run: **{S['scanned']}**  |  Google requests this run: **{S['g_calls']}**"
    )


def show_table():
    if S["rows"]:
        df = pd.DataFrame(S["rows"])
        table_slot.dataframe(df, use_container_width=True, hide_index=True)
        return df
    return None


def run_batch(found, area_name):
    """De-duplicate, scan the websites in parallel, and store rows. True when finished."""
    batch = []
    for b in found:
        k = biz_key(b)
        if not k or k in S["seen"]:
            continue
        S["seen"].add(k)
        batch.append(b)
    batch = batch[: max(max_sites - S["scanned"], 0)]
    S["scanned"] += len(batch)

    def work(b):
        emails = set(b["emails"])
        if b["website"] and not (gmail_only and any(is_gmail(e) for e in emails)):
            emails |= scan_site(b["website"], delay, respect_robots, gmail_only)
        return b, emails

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, b) for b in batch]
        for f in as_completed(futures):
            try:
                b, emails = f.result()
            except Exception:  # noqa: BLE001
                continue
            gmails = sorted(e for e in emails if is_gmail(e))
            others = sorted(e for e in emails if not is_gmail(e))
            wanted = set(gmails) if gmail_only else set(emails)
            if not wanted or not (wanted - S["emails_seen"]):
                continue  # nothing found, or same address already collected
            S["emails_seen"] |= wanted
            S["rows"].append({
                "Business": b["name"],
                "Location": area_name,
                "Gmail": "; ".join(gmails),
                "Other emails": "; ".join(others),
                "Email style": email_type((gmails or others)[0]),
                "Phone": b["phone"],
                "Website": b["website"],
                "Address": b["address"],
                "Source": b["source"],
            })
    show_stats()
    show_table()
    return len(S["emails_seen"]) >= target or S["scanned"] >= max_sites


if start:
    if use_google and not api_key:
        st.warning("Google Places is enabled but no API key was given; running OpenStreetMap only.")
        use_google = False
    if not (use_osm or use_google):
        st.error("Enable at least one data source.")
        st.stop()

    areas = []
    for country, cc, city, lat, lon in selected:
        areas.append({"name": f"{city}, {country}", "bbox": bbox_km(lat, lon, radius_km), "cc": cc})
    for place in custom_places:
        try:
            a = custom_area(place, radius_km)
        except Exception as e:  # noqa: BLE001
            st.warning(f"Could not look up '{place}': {e}")
            continue
        if a:
            areas.append(a)
        else:
            st.warning(f"Place not found: {place}")
    if not areas:
        st.error("No valid locations.")
        st.stop()

    S["scanned"], S["g_calls"] = 0, 0
    extra_terms = [x.strip() for x in extra.split(",") if x.strip()]
    counter = {"n": 0}
    progress = st.progress(0.0)
    status = st.empty()
    finished = False
    google_errors = 0
    show_stats()

    for i, area in enumerate(areas):
        if finished:
            break

        if use_osm:
            status.write(f"**{area['name']}**: OpenStreetMap search...")
            try:
                finished = run_batch(osm_businesses(tag, area["bbox"]), area["name"])
            except Exception as e:  # noqa: BLE001
                st.warning(f"OSM failed for {area['name']}: {e}")

        if use_google and not finished:
            queries = build_queries(tag, area["cc"], extra_terms, max_queries)
            area_tiles = tiles(area["bbox"], grid)
            for t_idx, rect in enumerate(area_tiles):
                if finished or counter["n"] >= max_google or google_errors >= 3:
                    break
                for q in queries:
                    if finished or counter["n"] >= max_google or google_errors >= 3:
                        break
                    status.write(
                        f"**{area['name']}** - tile {t_idx + 1}/{len(area_tiles)} - "
                        f"searching '{q}' and scanning websites..."
                    )
                    try:
                        found = google_businesses(q, api_key, rect, counter=counter, cap=max_google)
                        google_errors = 0
                    except Exception as e:  # noqa: BLE001
                        google_errors += 1
                        S["g_calls"] = counter["n"]
                        st.warning(f"Google failed for '{q}' in {area['name']}: {e}")
                        continue
                    S["g_calls"] = counter["n"]
                    finished = run_batch(found, area["name"])

        progress.progress((i + 1) / len(areas))

    S["g_calls"] = counter["n"]
    show_stats()
    n_found = len(S["emails_seen"])
    if n_found >= target:
        status.success(f"Target reached: {n_found} emails collected.")
    elif S["scanned"] >= max_sites:
        status.warning(f"Stopped at the website limit with {n_found} emails. Raise the limit or add locations.")
    elif counter["n"] >= max_google:
        status.warning(f"Stopped at the Google request limit with {n_found} emails. Raise the limit or add locations.")
    else:
        status.warning(
            f"Finished all locations with {n_found} emails (target {int(target)}). "
            "Add more cities, raise tiles, or untick 'Gmail addresses only' to collect more."
        )

show_stats()
df = show_table()
if df is not None:
    st.download_button(
        "Download CSV",
        df.to_csv(index=False).encode("utf-8"),
        file_name="shop_contacts.csv",
        mime="text/csv",
    )
