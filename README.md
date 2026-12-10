# Nijmegen: do houses appear on agent sites before Funda?

A 14-day test. Every hour a GitHub Action checks the "aanbod" pages of 10 Nijmegen estate agents
(koop only, Nijmegen incl. Lent and Oosterhout) and records when each new house is first seen.
It compares that with when the same house appears on Funda.

Live page: GitHub Pages of this repo (`docs/index.html`).

## What is stored

Only address, postcode, price, status and links (`docs/data/houses.json`, `houses.csv`).
No photos, no descriptions. `first_seen_agent` and `first_seen_funda` are set once and never
overwritten. Houses already listed at the start are marked `existing` and left out of the stats.
`runs.csv` logs every check per source (status, listings found), so a broken or blocking site shows up.

## Sources

| Agent | Page |
|---|---|
| Hans Janssen | https://www.hansjanssen.nl/wonen/ |
| Kolmeijer | https://www.kolmeijernijmegen.nl/aanbod/ (pages 1-3, newest first) |
| InBeeld | https://www.inbeeldmakelaardij.nl/woningaanbod/ |
| Rob Disbergen | https://robdisbergen.nl/woningaanbod/ (6 newest) |
| Driessen | https://driessenmakelaardij.nl/woningaanbod/ (all pages) |
| ST Makelaars | https://stmakelaars.nl/wonen/aanbod (the site's own JSON feed) |
| Wonen met Rutger | https://wonenmetrutger.nl/woningaanbod/ |
| Hestia | https://hestia.nl/aanbod/ |
| Level2 | https://www.level2makelaars.nl/aanbod/woningaanbod/ (all pages) |
| Soeteman | https://soeteman.nl/woningaanbod/ |

Swapped out at the start (Dec 2026): Beaufort (1 active Nijmegen listing), Hermsen (site did not
answer), Ooststede (4 active Nijmegen listings). Their parsers are kept in `scraper/sources.py`.

## Funda

Funda answers automated requests with a CAPTCHA page. The script makes one normal request per hour
and logs "blocked (captcha)"; it never tries to get around it.

The Funda time therefore comes from **Funda's own alert emails**: a saved search
(Nijmegen, koop, instant/"direct" email alerts) sent to a mailbox that this job reads over IMAP.
The moment the mailbox received the alert is the Funda time. Set these repo secrets:

- `FUNDA_IMAP_USER` – the mailbox address (best a new Gmail used only for this)
- `FUNDA_IMAP_PASSWORD` – a Gmail app password for it
- `FUNDA_IMAP_HOST` – optional, default `imap.gmail.com`

Only emails received after the test started are used; only a hash of each email id is stored.

## Run by hand

Actions tab → hourly-check → Run workflow. Locally: `pip install -r requirements.txt` then
`python scraper/run.py`. The job disables itself after 14 days.
