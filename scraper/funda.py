"""Funda side of the test.

1. web():   one normal request to the Funda search page (page 2 only if page 1 worked).
            Funda answers bots with a CAPTCHA page. We never try to get around it:
            the run is just logged as "blocked".
2. email(): Funda's own "new house" alert emails (a saved search with instant alerts),
            read over IMAP. The time Gmail received the alert is the Funda time.
            Needs secrets FUNDA_IMAP_USER and FUNDA_IMAP_PASSWORD (a Gmail app password).
"""
import email
import email.header
import email.utils
import hashlib
import imaplib
import os
import re
import time
from datetime import datetime, timezone
from html import unescape
from urllib.parse import unquote

from normalize import clean, is_nijmegen, POSTCODE_RE
import sources

SEARCH = 'https://www.funda.nl/zoeken/koop?selected_area=["nijmegen"]&publication_date="1"'
DETAIL_RE = re.compile(
    r"funda\.nl/(?:en/)?(?:detail/)?koop/([a-z0-9-]+)/([a-z0-9-]+?)(?:/(\d{6,9}))?/", re.I)
TYPES = {"huis", "appartement", "parkeergelegenheid", "bouwgrond", "garage", "woonboot",
         "object", "ligplaats", "standplaats"}


def from_url(url):
    """Address from a Funda link: /detail/koop/nijmegen/huis-pijlpuntstraat-10/43123456/
    (or the older /koop/nijmegen/huis-43123456-pijlpuntstraat-10/)."""
    m = DETAIL_RE.search(url)
    if not m:
        return None
    city, slug = m.group(1), m.group(2)
    parts = slug.split("-")
    if parts and parts[0] in TYPES:
        parts = parts[1:]
    if parts and re.fullmatch(r"\d{6,9}", parts[0]):  # old style with id first
        parts = parts[1:]
    if not parts:
        return None
    clean_url = "https://www." + m.group(0)  # without tracking parameters
    return {"address": " ".join(parts), "city": city.replace("-", " "), "url": clean_url}


def _links(text):
    text = unescape(text)
    for _ in range(3):  # tracking links may hold the real link url-encoded
        text = text + " " + unquote(text)
    seen, out = set(), []
    for m in DETAIL_RE.finditer(text):
        found = from_url(m.group(0))
        if found and found["url"] not in seen:
            seen.add(found["url"])
            out.append(found)
    return out


def web():
    """Returns (listings, pages, status). status is 'ok', 'blocked (captcha)' or an error."""
    out, pages = [], 0
    for n in (1, 2):
        url = SEARCH if n == 1 else SEARCH + "&search_result=2"
        r = sources.fetch(url)
        if r is None:
            break
        body = r.text
        if "captcha" in body.lower() and "bijna op de pagina" in body.lower():
            return out, pages, "blocked (captcha)"
        pages += 1
        found = [f for f in _links(body) if f["url"] not in {o["url"] for o in out}]
        out.extend(found)
        if n == 1 and "search_result=2" not in body:
            break
    return out, pages, "ok"


def email_alerts(since_utc, seen_ids):
    """Read Funda alert emails received after since_utc. Returns (listings, n_emails, status).
    Each listing gets 'time' = when the mailbox received the alert (UTC ISO)."""
    user = os.environ.get("FUNDA_IMAP_USER", "").strip()
    pw = os.environ.get("FUNDA_IMAP_PASSWORD", "").replace(" ", "").strip()
    host = os.environ.get("FUNDA_IMAP_HOST", "imap.gmail.com").strip() or "imap.gmail.com"
    if not user or not pw:
        return [], 0, "not connected", []
    out, n, empty = [], 0, []
    m = imaplib.IMAP4_SSL(host)
    try:
        m.login(user, pw)
        m.select("INBOX", readonly=True)
        since = since_utc.strftime("%d-%b-%Y")
        typ, data = m.search(None, f'(SINCE "{since}" FROM "funda")')
        ids = data[0].split() if typ == "OK" and data and data[0] else []
        for i in ids:
            typ, msg = m.fetch(i, "(INTERNALDATE BODY.PEEK[])")
            if typ != "OK" or not msg or not isinstance(msg[0], tuple):
                continue
            meta, raw = msg[0]
            parsed = email.message_from_bytes(raw)
            mid = (parsed.get("Message-ID") or "").strip() or f"uid-{i.decode()}"
            mid = hashlib.sha1(mid.encode()).hexdigest()[:16]  # store no mail details
            if mid in seen_ids:
                continue
            got = imaplib.Internaldate2tuple(meta)  # local struct_time of the runner
            if got:
                when = datetime.fromtimestamp(time.mktime(got), tz=timezone.utc)
            else:
                when = email.utils.parsedate_to_datetime(parsed.get("Date")).astimezone(timezone.utc)
            seen_ids.add(mid)
            if when < since_utc:
                continue
            n += 1
            body = ""
            for part in parsed.walk():
                if part.get_content_type() in ("text/html", "text/plain"):
                    try:
                        body += part.get_payload(decode=True).decode(
                            part.get_content_charset() or "utf-8", "replace") + "\n"
                    except Exception:
                        pass
            found = _links(body)
            if not found:  # welcome mail, or a format this reader does not know yet
                subj = str(email.header.make_header(email.header.decode_header(parsed.get("Subject") or "")))
                empty.append(clean(subj)[:60])
            for f in found:
                f["time"] = when.isoformat(timespec="seconds").replace("+00:00", "Z")
                f["price_text"] = _price_near(body, f["address"])
                out.append(f)
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return out, n, "ok", empty


def _price_near(body, address):
    text = clean(re.sub(r"<[^>]+>", " ", unescape(body)))
    words = address.split()
    if not words:
        return ""
    i = text.lower().find(words[0].lower())
    if i < 0:
        return ""
    m = re.search(r"€\s*[\d.]+[^€]{0,12}", text[i:i + 400])
    return m.group(0) if m else ""


def keep(listing):
    return is_nijmegen(listing.get("city", ""))
