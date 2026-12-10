"""One small parser per estate agent. Each returns a list of listings:
{address, city, postcode, price_text, status, url, agent_date}
Only address, price, status and the link are kept: never photos or texts.
"""
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from normalize import clean, postcode, POSTCODE_RE

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8",
}
PAUSE = 3.0  # seconds between any two requests
MAX_PAGES = 15

_session = requests.Session()
_session.headers.update(HEADERS)
_last = [0.0]


class FetchError(Exception):
    pass


def fetch(url, want_json=False):
    wait = PAUSE - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        r = _session.get(url, timeout=30)
    except (requests.ConnectionError, requests.Timeout):
        time.sleep(10)  # short network hiccup: try once more
        r = _session.get(url, timeout=30)
    finally:
        _last[0] = time.time()
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise FetchError(f"HTTP {r.status_code} on {url}")
    return r.json() if want_json else r


def soup(r):
    return BeautifulSoup(r.content, "html.parser")


def txt(node, sel=None):
    if node is None:
        return ""
    if sel:
        node = node.select_one(sel)
        if node is None:
            return ""
    return clean(node.get_text(" ", strip=True))


def split_place(text):
    """'6511 TH Nijmegen' -> ('Nijmegen', '6511TH')."""
    text = clean(text)
    pc = postcode(text)
    city = clean(POSTCODE_RE.sub(" ", text)) if pc else text
    return city, pc


def item(address, place, price_text, status, url, agent_date=""):
    city, pc = split_place(place)
    return {"address": clean(address), "city": city.title() if city.isupper() else city,
            "postcode": pc, "price_text": clean(price_text), "status": clean(status).lower(),
            "url": url, "agent_date": agent_date}


def paged(first_url, page_url, parse, max_pages=MAX_PAGES):
    """Fetch page 1, 2, ... until a page brings no new listings."""
    out, seen, pages = [], set(), 0
    for n in range(1, max_pages + 1):
        url = first_url if n == 1 else page_url.format(n=n)
        r = fetch(url)
        if r is None:
            break
        pages += 1
        new = [i for i in parse(r) if i["url"] not in seen]
        if not new:
            break
        for i in new:
            seen.add(i["url"])
        out.extend(new)
    return out, pages


# ---------------------------------------------------------------- agents

def hansjanssen():
    r = fetch("https://www.hansjanssen.nl/wonen/")
    out = []
    for c in soup(r).select("div.card-house"):
        a = c.select_one("a[href*='/wonen/object/']")
        if not a:
            continue
        out.append(item(txt(c, ".card-house__title"), txt(c, ".card-house__address"),
                        txt(c, ".card-house__price"), txt(c, ".card-house__label"),
                        urljoin(r.url, a["href"])))
    return out, 1


def kolmeijer():
    def parse(r):
        return [item(txt(c, ".grid-house-item__title"), txt(c, ".grid-house-item__city"),
                     txt(c, ".grid-house-item__price"),
                     txt(c, "[class*=label], [class*=status], [class*=sticker]"),
                     urljoin(r.url, c["href"]))
                for c in soup(r).select("a.grid-house-item[href]")]
    return paged("https://www.kolmeijernijmegen.nl/aanbod/",
                 "https://www.kolmeijernijmegen.nl/aanbod/page/{n}/", parse, max_pages=3)


def inbeeld():
    r = fetch("https://www.inbeeldmakelaardij.nl/woningaanbod/")
    out = []
    for c in soup(r).select("div.list-house"):
        a = c.select_one("a.list-house-outer[href]")
        if not a:
            continue
        # The page shows a ribbon image on every sold house.
        status = "verkocht" if c.select_one(".sold-ribbon") else ""
        out.append(item(txt(c, ".house-street-no"), txt(c, ".house-zipcode-city"),
                        txt(c, ".list-price"), status, urljoin(r.url, a["href"])))
    return out, 1


def robdisbergen():
    # Newest first; page 1 shows the 6 newest, enough when checked every hour.
    r = fetch("https://robdisbergen.nl/woningaanbod/")
    out = []
    for c in soup(r).select("div.product-loop"):
        a = c.select_one("a[href]")
        if not a:
            continue
        classes = c.get("class", [])
        d = next((x for x in classes if re.fullmatch(r"20\d{6}", x)), "")
        agent_date = f"{d[:4]}-{d[4:6]}-{d[6:]}" if d else ""
        status = txt(c, ".availability-tag")
        if "filter-sold" in classes:
            status = status or "verkocht"
        out.append(item(txt(c, ".title h2"), txt(c, ".title h5"),
                        txt(c, ".product-price"), status, urljoin(r.url, a["href"]), agent_date))
    return out, 1


def driessen():
    def parse(r):
        out = []
        for c in soup(r).select(".realworks-results__item"):
            a = c.select_one("a[href*='/woning/']")
            if a:
                out.append(item(txt(c, ".realworks-results__item-title--address"),
                                txt(c, ".realworks-results__item-title--city"),
                                txt(c, ".realworks-results__item-price"),
                                txt(c, ".status-banner"), urljoin(r.url, a["href"])))
        return out
    return paged("https://driessenmakelaardij.nl/woningaanbod/",
                 "https://driessenmakelaardij.nl/woningaanbod/page/{n}/", parse)


def stmakelaars():
    # The site's own listing feed (the same data its search page shows).
    data = fetch("https://stmakelaars.nl/api/properties/available.json", want_json=True)
    out = []
    for o in data.get("objects", []):
        addr = " ".join(x for x in [o.get("street_name"), str(o.get("house_number") or ""),
                                    o.get("house_number_addition") or ""] if x)
        price = o.get("buy_price")
        price_text = f"€ {price:,} k.k.".replace(",", ".") if price else ("huur" if o.get("rent_price") else "")
        out.append(item(addr, f"{o.get('zip_code') or ''} {o.get('place') or ''}", price_text,
                        o.get("object_registration") or "",
                        f"https://stmakelaars.nl/wonen/aanbod/{o.get('slug')}",
                        (o.get("publish_date") or "")[:19]))
    return out, 1


def wonenmetrutger():
    r = fetch("https://wonenmetrutger.nl/woningaanbod/")
    out = []
    for c in soup(r).select("div.house"):
        a = c.select_one("a.coverlink[href], a[href*='/woningaanbod/']")
        if not a:
            continue
        out.append(item(txt(c, "h4"), txt(c, ".place"), txt(c, ".price"),
                        txt(c, ".status"), urljoin(r.url, a["href"])))
    return out, 1


def _realworks_list(first_url, page_url):
    """Realworks 'aanbodEntry' sites (Ooststede, Level2)."""
    def parse(r):
        out = []
        for c in soup(r).select("li.aanbodEntry"):
            a = c.select_one("a.aanbodEntryLink[href]")
            if not a:
                continue
            url = urljoin(r.url, a["href"])
            addr = txt(c, ".street-address")
            place = txt(c, ".zipcity")
            m = re.search(r"/woningaanbod/([^/]+)/(koop|huur)/[a-z]+-\d+-([^/]+)/", url)
            if m:
                if not addr:
                    addr = m.group(3).replace("-", " ")
                if not place:
                    place = m.group(1).replace("-", " ")
                if m.group(2) == "huur":
                    continue
            out.append(item(addr, place, txt(c, ".koopprijs .kenmerkValue") or txt(c, ".kenmerkValue"),
                            txt(c, ".objectstatusbanner"), url))
        return out
    return paged(first_url, page_url, parse)


def ooststede():
    return _realworks_list("https://www.ooststede.nl/aanbod/woningaanbod/",
                           "https://www.ooststede.nl/aanbod/woningaanbod/pagina-{n}/")


def level2():
    return _realworks_list("https://www.level2makelaars.nl/aanbod/woningaanbod/",
                           "https://www.level2makelaars.nl/aanbod/woningaanbod/pagina-{n}/")


def hestia():
    r = fetch("https://hestia.nl/aanbod/")
    out = []
    for c in soup(r).select("div.aw-card"):
        a = c.select_one("a[href*='/object/']")
        if not a:
            continue
        lower = [txt(x) for x in c.select(".aw-card-lower-body > div")]
        price = next((x for x in lower if "k.k" in x or "v.o.n" in x or "p/m" in x), "")
        out.append(item(txt(c, "h5"), txt(c, ".aw-card-body p"), price,
                        txt(c, ".aw_badge").replace("Status:", ""), urljoin(r.url, a["href"])))
    return out, 1


def soeteman():
    r = fetch("https://soeteman.nl/woningaanbod/")
    out = []
    for c in soup(r).select("a.house-card__link[href]"):
        sub = txt(c, ".house-card__subtitle")
        place, _, price = sub.partition("·")
        out.append(item(txt(c, ".house-card__title"), place, price,
                        txt(c, ".house-status"), urljoin(r.url, c["href"])))
    return out, 1


def beaufort():
    def parse(r):
        out = []
        for c in soup(r).select("article.card--object"):
            a = c.select_one("a[href*='/woning/']")
            if not a:
                continue
            title = txt(c, ".card__title")  # "Haagbeukstraat 5 Haagbeukstraat 5, Lent"
            street = txt(c, ".card__title h2")
            city = title.rsplit(",", 1)[1] if "," in title else ""
            out.append(item(street, city, txt(c, ".woning__prijs"), txt(c, ".woning__objectstatus"),
                            urljoin(r.url, a["href"])))
        return out
    return paged("https://www.beaufortmakelaars.nl/woningen/",
                 "https://www.beaufortmakelaars.nl/woningen/page/{n}/", parse, max_pages=4)


def hermsen():
    r = fetch("https://www.hermsenmakelaars.nl/")
    links = {urljoin(r.url, a["href"]) for a in soup(r).select("a[href]")}
    raise FetchError(f"no parser yet; site answered with {len(links)} links")


# All parsers written. ACTIVE (below) is what each run checks.
ALL = {
    "Hans Janssen": (hansjanssen, "https://www.hansjanssen.nl/wonen/"),
    "Kolmeijer": (kolmeijer, "https://www.kolmeijernijmegen.nl/aanbod/"),
    "InBeeld": (inbeeld, "https://www.inbeeldmakelaardij.nl/woningaanbod/"),
    "Rob Disbergen": (robdisbergen, "https://robdisbergen.nl/woningaanbod/"),
    "Driessen": (driessen, "https://driessenmakelaardij.nl/woningaanbod/"),
    "ST Makelaars": (stmakelaars, "https://stmakelaars.nl/wonen/aanbod"),
    "Wonen met Rutger": (wonenmetrutger, "https://wonenmetrutger.nl/woningaanbod/"),
    "Ooststede": (ooststede, "https://www.ooststede.nl/aanbod/woningaanbod/"),
    "Hestia": (hestia, "https://hestia.nl/aanbod/"),
    "Level2": (level2, "https://www.level2makelaars.nl/aanbod/woningaanbod/"),
    "Soeteman": (soeteman, "https://soeteman.nl/woningaanbod/"),
    "Beaufort": (beaufort, "https://www.beaufortmakelaars.nl/woningen/"),
    "Hermsen": (hermsen, "https://www.hermsenmakelaars.nl/"),
}

# The 10 agents in the test. Swapped out (Dec 2026 check of active Nijmegen koop listings):
#   Beaufort (1 listing) -> Hestia, Hermsen (site did not answer) -> Level2,
#   Ooststede (4 listings) -> Soeteman. Hestia, Level2, Soeteman are next in the
#   juistemakelaar.nl Nijmegen ranking by sales.
ACTIVE = ["Hans Janssen", "Kolmeijer", "InBeeld", "Rob Disbergen", "Driessen",
          "ST Makelaars", "Wonen met Rutger", "Hestia", "Level2", "Soeteman"]
AGENTS = {k: ALL[k] for k in ACTIVE}
