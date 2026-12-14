"""Shop Contact Finder - hybrid (OpenStreetMap + Google Places) business email finder.

Searches for businesses by tag + location, visits their public websites
(respecting robots.txt) and collects published email addresses, with a
focus on Gmail addresses.
"""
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
UA = "ShopContactFinder/1.0 (+https://github.com/your-name/shop-contact-finder)"
HEADERS = {"User-Agent": UA, "Accept-Language": "en,de;q=0.7,fr;q=0.6,es;q=0.5,*;q=0.3"}
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}

CITY_TYPES = {
    "city", "town", "village", "suburb", "municipality", "borough",
    "city_district", "quarter", "neighbourhood", "hamlet",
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
    "mx": "es", "ar": "es", "co": "es", "cl": "es", "it": "it", "nl": "nl",
    "pt": "pt", "br": "pt",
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

_robots_cache = {}
_robots_lock = threading.Lock()


# ----------------------------------------------------------------------------
# Location handling
# ----------------------------------------------------------------------------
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


def overpass(query):
    last = None
    for url in OVERPASS_URLS:
        try:
            r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=120)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = str(e)
        time.sleep(2)
    raise RuntimeError(f"Overpass failed: {last}")


def bbox_around(lat, lon, dlat=0.12, dlon=0.18):
    return (lat - dlat, lat + dlat, lon - dlon, lon + dlon)  # south, north, west, east


def expand_areas(location, max_cities):
    """Turn a place name into a list of areas (cities) to search."""
    loc = geocode(location)
    if not loc:
        return [], None
    cc = (loc.get("address") or {}).get("country_code", "")
    s, n, w, e = (float(x) for x in loc["boundingbox"])  # S, N, W, E
    ptype = loc.get("type", "")

    # A single city/town: search just its bounding box
    if ptype in CITY_TYPES:
        return [{"name": location, "bbox": (s, n, w, e)}], cc

    # A region/state/country: find its biggest cities
    if loc.get("osm_type") == "relation":
        aid = 3600000000 + int(loc["osm_id"])
        q = (
            f"[out:json][timeout:90];area(id:{aid})->.a;"
            f'node["place"~"^(city|town)$"](area.a);out tags center 800;'
        )
        try:
            els = overpass(q).get("elements", [])
        except RuntimeError:
            els = []

        def pop(el):
            try:
                return int(re.sub(r"\D", "", el.get("tags", {}).get("population", "0")) or 0)
            except ValueError:
                return 0

        els = sorted(els, key=pop, reverse=True)[:max_cities]
        areas = []
        for el in els:
            nm = el.get("tags", {}).get("name")
            if nm and "lat" in el:
                areas.append({"name": f"{nm}, {location}", "bbox": bbox_around(el["lat"], el["lon"])})
        if areas:
            return areas, cc

    # Fallback: use the bounding box as-is
    return [{"name": location, "bbox": (s, n, w, e)}], cc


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


def google_businesses(query, api_key, max_pages=3):
    out, token = [], None
    for _ in range(max_pages):
        body = {"textQuery": query, "pageSize": 20}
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
    if len(candidates) < 3:
        for pth in FALLBACK_PATHS:
            if base + pth not in candidates:
                candidates.append(base + pth)

    for page in candidates[:5]:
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


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------
st.set_page_config(page_title="Shop Contact Finder", layout="wide")
st.title("Shop Contact Finder")
st.caption("Hybrid search (OpenStreetMap + Google Places) that collects publicly listed business emails, focused on Gmail.")

with st.sidebar:
    st.header("Settings")
    use_osm = st.checkbox("Use OpenStreetMap (free)", value=True)
    use_google = st.checkbox("Use Google Places (needs API key)", value=True)
    api_key = ""
    if use_google:
        api_key = st.secrets.get("GOOGLE_API_KEY", "") if hasattr(st, "secrets") else ""
        if not api_key:
            api_key = st.text_input("Google API key", type="password")
    gmail_only = st.checkbox("Gmail addresses only", value=True)
    max_cities = st.slider("Max cities (for countries/regions)", 1, 100, 10)
    max_queries = st.slider("Search variants per city (Google)", 1, 8, 4)
    max_sites = st.slider("Max websites to scan per run", 20, 2000, 300, step=20)
    delay = st.slider("Delay between pages on one site (s)", 0.5, 5.0, 1.0, step=0.5)
    workers = st.slider("Parallel site scans", 1, 12, 6)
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
location = st.text_input("Location (city, state or country)", placeholder="Germany, Texas, Manchester...")
extra = st.text_input("Extra search terms (optional, comma-separated)", placeholder="3D-Druck Service, impression 3D")

if "rows" not in st.session_state:
    st.session_state["rows"] = []

start = st.button("Start search", type="primary", disabled=not (tag and location))

table_slot = st.empty()


def show_table():
    rows = st.session_state["rows"]
    if rows:
        df = pd.DataFrame(rows)
        table_slot.dataframe(df, use_container_width=True, hide_index=True)
        return df
    return None


if start:
    st.session_state["rows"] = []
    if use_google and not api_key:
        st.warning("Google Places is enabled but no API key was given; running OpenStreetMap only.")
        use_google = False
    if not (use_osm or use_google):
        st.error("Enable at least one data source.")
        st.stop()

    with st.spinner("Resolving location..."):
        try:
            areas, cc = expand_areas(location, max_cities)
        except Exception as e:  # noqa: BLE001
            st.error(f"Could not resolve location: {e}")
            st.stop()
    if not areas:
        st.error("Location not found.")
        st.stop()

    st.info(f"Searching {len(areas)} area(s): " + ", ".join(a["name"].split(",")[0] for a in areas[:15]) + (" ..." if len(areas) > 15 else ""))
    extra_terms = [x.strip() for x in extra.split(",") if x.strip()]
    queries = build_queries(tag, cc, extra_terms, max_queries)

    progress = st.progress(0.0)
    status = st.empty()
    seen, scanned = set(), 0

    for i, area in enumerate(areas):
        if scanned >= max_sites:
            status.write("Reached the max website limit for this run.")
            break
        status.write(f"Area {i + 1}/{len(areas)}: **{area['name']}** - finding businesses...")
        found = []
        if use_osm:
            try:
                found += osm_businesses(tag, area["bbox"])
            except Exception as e:  # noqa: BLE001
                st.warning(f"OSM failed for {area['name']}: {e}")
        if use_google:
            city_label = area["name"]
            for q in queries:
                try:
                    found += google_businesses(f"{q} in {city_label}", api_key)
                except Exception as e:  # noqa: BLE001
                    st.warning(f"Google failed for '{q}' in {city_label}: {e}")
                    break

        # de-duplicate, merging emails
        batch = []
        for b in found:
            k = biz_key(b)
            if not k or k in seen:
                continue
            seen.add(k)
            batch.append(b)
        batch = batch[: max_sites - scanned]
        scanned += len(batch)

        status.write(f"Area {i + 1}/{len(areas)}: **{area['name']}** - scanning {len(batch)} websites...")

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
                if gmail_only and not gmails:
                    continue
                if not emails:
                    continue
                st.session_state["rows"].append({
                    "Business": b["name"],
                    "Area": area["name"].split(",")[0],
                    "Gmail": "; ".join(gmails),
                    "Other emails": "; ".join(others),
                    "Email style": email_type((gmails or others)[0]),
                    "Phone": b["phone"],
                    "Website": b["website"],
                    "Address": b["address"],
                    "Source": b["source"],
                })
        show_table()
        progress.progress((i + 1) / len(areas))

    status.write(f"Done. Scanned {scanned} websites, found {len(st.session_state['rows'])} businesses with emails.")

df = show_table()
if df is not None:
    st.download_button(
        "Download CSV",
        df.to_csv(index=False).encode("utf-8"),
        file_name="shop_contacts.csv",
        mime="text/csv",
    )
