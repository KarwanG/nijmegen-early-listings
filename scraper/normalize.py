"""Address normalisation, so the same house matches across sites."""
import re
import unicodedata
from difflib import SequenceMatcher

# Words some sites write short and others in full. Applied to both sides the same way.
TOKEN_MAP = {
    "st": "sint", "burg": "burgemeester", "mr": "meester", "dr": "dokter",
    "prof": "professor", "kon": "koning", "mgr": "monseigneur", "v": "van",
}
# Words dropped from the house-number part ("52 -ong" = not numbered yet).
DROP_WORDS = {"ong", "bouwnummer", "bwnr", "bouwnr"}

POSTCODE_RE = re.compile(r"\b(\d{4})\s?([A-Za-z]{2})\b")
NIJMEGEN_RE = re.compile(r"\b(nijmegen|lent|oosterhout|ressen)\b")


def strip_accents(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def tokens(s):
    s = strip_accents(s or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return [TOKEN_MAP.get(t, t) for t in s.split()]


def split_address(text):
    """'van Nispenstraat 186A' -> ('van nispenstraat', '186', 'a')."""
    text = clean(text)
    text = re.sub(r"\(.*?\)", " ", text)
    m = re.match(r"^(.+?)\s+(\d+)\s*(.*)$", text)
    if not m:
        return clean(text), "", ""
    street, num, add = m.group(1), m.group(2), m.group(3)
    add_tokens = [t for t in tokens(add) if t not in DROP_WORDS]
    return street, num, "".join(add_tokens)


def street_key(street):
    return "".join(tokens(street))


def address_key(text):
    street, num, add = split_address(text)
    return street_key(street) + num + add


def postcode(text):
    m = POSTCODE_RE.search(text or "")
    return (m.group(1) + m.group(2).upper()) if m else ""


def is_nijmegen(city_text, pc=""):
    t = strip_accents(city_text or "").lower()
    if NIJMEGEN_RE.search(t):
        # Oosterhout in Noord-Brabant has postcodes 49xx; the Nijmegen one is 66xx.
        if "oosterhout" in t and pc and not pc.startswith("66"):
            return False
        return True
    if not t.strip() and pc:
        n = int(pc[:4])
        return 6500 <= n <= 6546 or pc[:4] in ("6663", "6665", "6666", "6668", "6678")
    return False


def parse_price(text):
    """Return (price_eur or None, is_koop). Rentals ('p/m', 'per maand') are not koop."""
    t = clean(text).lower()
    if re.search(r"p/m|per maand|p\.m\.|/mnd|huur", t):
        return None, False
    m = re.search(r"€\s*([\d.]+)", t) or re.search(r"([\d]{1,3}(?:\.\d{3})+)", t)
    if not m:
        return None, True
    try:
        return int(m.group(1).replace(".", "")), True
    except ValueError:
        return None, True


def same_house(a_key_parts, b_key_parts):
    """Fuzzy match: same number+addition and very similar street name."""
    sa, na, aa = a_key_parts
    sb, nb, ab = b_key_parts
    if not na or na != nb or aa != ab:
        return False
    if sa == sb or (len(sa) > 5 and len(sb) > 5 and (sa in sb or sb in sa)):
        return True
    return SequenceMatcher(None, sa, sb).ratio() >= 0.88


def key_parts(text):
    street, num, add = split_address(text)
    return street_key(street), num, add
