#!/usr/bin/env python3
"""
eTRAKiT building permit and planning project scraper.

Enumerates building permits by ID pattern (BLDG{YY}-{NNNN}).
Enumerates planning projects by prefix (D{YY}-, RD{YY}-, DB{YY}-, etc).
Reads permit config (base URL, ID pattern) from agencies.yaml.

Usage:
    python etrakit.py fetch                     # scan current year, resume from last
    python etrakit.py fetch --year 2025         # scan specific year
    python etrakit.py fetch --full              # full rescan
    python etrakit.py fetch --agency oceanside  # explicit agency
    python etrakit.py enrich --year 2026        # re-fetch housing permits with extended fields
    python etrakit.py projects                  # scan planning projects for current year
    python etrakit.py projects --year 2024      # specific year
    python etrakit.py refresh                   # re-check status of open permits/projects

Requires: requests, beautifulsoup4, pyyaml
"""

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from lib import http

import requests
from bs4 import BeautifulSoup

import civic_utils
from civic_utils import load_agencies, agency_data_dir, log_failure

UA = "Mozilla/5.0 (X11; Linux x86_64) yimby-watchdog/1.0"

HOUSING_TYPES = {
    "BLD SFD OR DUPLEX", "BLD MULTI FAMILY", "BLD MID RISE",
    "BLD HIGH RISE", "BLD ACCESSORY DWELLING",
}

INFILL_TYPES = HOUSING_TYPES | {
    "BLD COMMERCIAL NEW", "BLD COMMERCIAL SHELL", "BLD COMMERCIAL ADDITION",
    "BLD LIVEWORK OR MIXED USE", "BLD ROOM ADDITION", "BLD MISC STRUCTURE",
    "BLD TI GENERAL", "BLD TI RESTAURANT", "BLD TI MEDICAL", "BLD TI HAZARDOUS",
    "BLD DEMOLITION", "BLD PARKING STRUCT", "BLD NEW RESTAURANT",
    "BLD COMMERCIAL PME",
}

PROJECT_PREFIXES = ["D", "RD", "DB", "ZA", "CUP", "RC", "RRP", "SC", "GPA", "EXT", "TPM", "H"]

# Statuses that no longer change. Everything else is re-checked by `refresh`.
TERMINAL_PERMIT_STATUSES = {"FINALED", "WITHDRAWN", "VOID", "EXPIRED", "CANCELED", "DENIED"}
# Approved projects stay open: they can still expire or get time extensions.
TERMINAL_PROJECT_STATUSES = {"CLOSED", "DENIED", "WITHDRAWN", "VOID", "EXPIRED",
                             "CANCELED", "FINALED", "COMPLETE"}


def write_jsonl(path, rows):
    """Write JSONL atomically so an interrupted run never truncates a year file."""
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


# What eTRAKiT answers for a permit number that does not exist: HTTP 500 with an
# ASP.NET NullReferenceException page from this method. Checked 2026-11-27 on
# numbers past the frontier, BLDG26-0000 and a bogus prefix; voided, withdrawn,
# expired and denied permits all still return 200 with a full page.
NOT_FOUND_MARKER = "Search_Permit.PermitDetails"


class PermitPageError(Exception):
    """The server answered, but not with a permit page or its not-found page."""


def fetch_permit(session, base_url, permit_no, enrich=False):
    """Fetch a single permit by direct URL.

    Returns a dict, or None when eTRAKiT says the number does not exist. Any
    other answer without a permit (a different 500, a 200 with no permit type,
    a maintenance page) raises PermitPageError, so callers count it as a
    request error and not as a miss: a miss is quiet by design, and a run of
    them is how the scan decides it has passed the newest permit.
    """
    url = f"{base_url}/Search/permit.aspx?activityNo={permit_no}"
    resp = session.get(url, timeout=30)
    if resp.status_code == 500 and NOT_FOUND_MARKER in resp.text:
        return None
    soup = BeautifulSoup(resp.text, "html.parser")

    def label(suffix):
        el = soup.find("span", id=lambda x: x and x.endswith(suffix) and "Lbl" not in x)
        return el.get_text(strip=True) if el else ""

    ptype = label("lblPermitType")
    if not ptype:
        raise PermitPageError(f"HTTP {resp.status_code}, {len(resp.text)} bytes, "
                              f"no permit type and not the not-found page")

    addr = ""
    addr_link = soup.find("a", id=lambda x: x and "hlSiteAddress" in str(x))
    if addr_link:
        addr = addr_link.get_text(strip=True)

    result = {
        "permit_no": permit_no,
        "type": ptype,
        "subtype": label("lblPermitSubtype"),
        "description": label("lblPermitDesc"),
        "status": label("lblPermitStatus"),
        "applied": label("lblPermitAppliedDate"),
        "approved": label("lblPermitApprovedDate"),
        "issued": label("lblPermitIssuedDate"),
        "finaled": label("lblPermitFinaledDate"),
        "expires": label("lblPermitExpirationDate"),
        "address": addr,
        "apn": "",
        "owner": "",
    }

    apn_link = soup.find("a", href=lambda x: x and "parcel.aspx?activityNo=" in str(x))
    if apn_link:
        apn_text = apn_link.get_text(strip=True)
        if apn_text:
            result["apn"] = apn_text

    if enrich:
        result.update(_extract_enriched(soup))

    return result


def _extract_enriched(soup):
    """Extract contacts, site info, linked activities from loaded page."""
    extra = {}

    # Site info
    site_csz = soup.find("span", id=lambda x: x and x.endswith("lblSiteCityStateZip"))
    if site_csz:
        extra["site_city_state_zip"] = site_csz.get_text(strip=True)

    lot_sqft = soup.find("span", id=lambda x: x and x.endswith("lblSiteLotSqFt"))
    if lot_sqft:
        extra["lot_sqft"] = lot_sqft.get_text(strip=True)

    prop_type = soup.find("span", id=lambda x: x and x.endswith("lblPropertyType"))
    if prop_type:
        extra["property_type"] = prop_type.get_text(strip=True)

    # APN from parcel link (more reliable than label)
    parcel_link = soup.find("a", href=lambda x: x and "parcel.aspx?activityNo=" in str(x))
    if parcel_link:
        apn_text = parcel_link.get_text(strip=True)
        if apn_text:
            extra["apn"] = apn_text

    # Contacts from RadGrid
    contacts = []
    contacts_panel = soup.find("span", id=lambda x: x and "rgContactInfo" in str(x))
    if contacts_panel:
        rows = contacts_panel.find_all("tr", class_=lambda c: c and ("rgRow" in c or "rgAltRow" in c))
        for tr in rows:
            cells = [td.get_text(strip=True) for td in tr.find_all("td")]
            if len(cells) >= 2 and cells[0]:
                contact = {"role": cells[0], "name": cells[1]}
                if len(cells) > 2 and cells[2]:
                    contact["phone"] = cells[2]
                if len(cells) > 3 and cells[3]:
                    contact["email"] = cells[3]
                if len(cells) > 4 and cells[4]:
                    contact["address"] = cells[4]
                if len(cells) > 5 and cells[5]:
                    contact["city_state_zip"] = cells[5]
                contacts.append(contact)
    if contacts:
        extra["contacts"] = contacts
        owner = next((c for c in contacts if c["role"] == "OWNER"), None)
        if owner:
            extra["owner"] = owner["name"]

    # Linked parent permits
    linked_parents = []
    parent_links = soup.find_all("a", href=lambda x: x and "permit.aspx?activityNo=" in str(x))
    for a in parent_links:
        parent_no = a.get_text(strip=True)
        if parent_no and parent_no != extra.get("permit_no", "") and "Go to Parent" in a.get("title", ""):
            linked_parents.append(parent_no)
    if linked_parents:
        extra["linked_parent"] = linked_parents

    return extra


def fetch_project(session, base_url, project_no):
    """Fetch a single planning project by direct URL. Returns dict or None."""
    url = f"{base_url}/Search/project.aspx?activityNo={project_no}"
    resp = session.get(url, timeout=30)
    soup = BeautifulSoup(resp.text, "html.parser")

    def label(suffix):
        el = soup.find("span", id=lambda x: x and x.endswith(suffix) and "Lbl" not in x)
        return el.get_text(strip=True) if el else ""

    ptype = label("lblProjectType")
    if not ptype:
        return None

    addr_link = soup.find("a", id=lambda x: x and "hlSiteAddress" in str(x))
    addr = addr_link.get_text(strip=True) if addr_link else ""

    apn = ""
    apn_link = soup.find("a", href=lambda x: x and "parcel.aspx?activityNo=" in str(x))
    if apn_link:
        apn_text = apn_link.get_text(strip=True)
        if apn_text:
            apn = apn_text

    return {
        "project_no": project_no,
        "type": ptype,
        "status": label("lblProjectstatus") or label("lblProjectStatus"),
        "status_date": label("lblProjectStatusDate"),
        "name": label("lblProjectName"),
        "description": label("lblProjectDesc"),
        "applied": label("lblProjectAppliedDate"),
        "approved": label("lblProjectApprovedDate"),
        "closed": label("lblProjectClosedDate"),
        "expires": label("lblProjectExpiredDate"),
        "address": addr,
        "apn": apn,
        "planner": label("lblProjectPlanner"),
    }


def search_project_numbers(session, base_url, prefix):
    """Search eTRAKit projects by prefix via Telerik AJAX postback. Returns list of project numbers."""
    search_url = f"{base_url}/Search/project.aspx"
    resp = session.get(search_url, timeout=15)
    soup = BeautifulSoup(resp.text, "html.parser")

    form_data = {}
    for inp in soup.find_all("input"):
        name = inp.get("name")
        if name:
            form_data[name] = inp.get("value", "")
    for sel in soup.find_all("select"):
        name = sel.get("name")
        if name:
            selected = sel.find("option", selected=True)
            form_data[name] = selected["value"] if selected else ""

    form_data["__EVENTTARGET"] = "ctl00$cplMain$btnSearch"
    form_data["__EVENTARGUMENT"] = ""
    form_data["ctl00$cplMain$ddSearchBy"] = "Project_Main.PROJECT_NO"
    form_data["ctl00$cplMain$ddSearchOper"] = "BEGINS WITH"
    form_data["ctl00$cplMain$txtSearchString"] = prefix
    form_data.pop("ctl00$cplMain$btnSearch", None)

    resp2 = session.post(search_url, data=form_data, timeout=30)
    escaped = re.escape(prefix)
    return sorted(set(re.findall(rf'{escaped}\d{{5}}', resp2.text)))


MAX_GAP_RECHECK = 200


class _TLSNameAdapter(requests.adapters.HTTPAdapter):
    """Verify the certificate fully, but against `name` instead of the URL's host.

    For an origin server reached by its own address that carries the public
    name's certificate: Oceanside's etrakit.cityofoceanside.com is the server
    behind crw.cityofoceanside.com's firewall, and since 2026-11-24 it presents a
    Let's Encrypt certificate for crw. The chain, the dates and the name are all
    still checked, so unlike a fingerprint pin this survives every renewal.
    """

    def __init__(self, name, **kw):
        self._name = name
        super().__init__(**kw)

    def init_poolmanager(self, *args, **kw):
        kw["assert_hostname"] = self._name
        kw["server_hostname"] = self._name
        super().init_poolmanager(*args, **kw)


def _make_session(retry_500=True, tls_name=None):
    """HTTP session with retries.

    eTRAKiT answers HTTP 500 for permit numbers that do not exist yet, so the
    sequential scanner passes retry_500=False: retrying every miss past the
    frontier with backoff cost ~20 minutes per run. The page then parses to
    None and counts as a miss.

    `tls_name` is a host entry's `tls_name` from agencies.yaml; see _TLSNameAdapter.
    """
    session = http.session()
    session.headers["User-Agent"] = UA
    retry = http.retry_policy()
    if not retry_500:
        retry.status_forcelist = frozenset(http.RETRY_STATUSES) - {500}
    if tls_name:
        session.mount("https://", _TLSNameAdapter(tls_name, max_retries=retry))
    else:
        session.mount("https://", requests.adapters.HTTPAdapter(max_retries=retry))
    return session


# The city can move eTRAKiT, put it behind a different firewall, renew a certificate
# under another name, or stand up a second copy, without telling anyone. Between
# 2026-11-24 and 2026-11-28 it did three of those at once. So every command picks its
# host at start-up rather than trusting one URL:
#   - the hosts are `permits.base_url`, then each `permits.mirrors` entry, in order;
#   - a host is used only if it returns our newest stored permit with the same type
#     and applied date. That rejects a host that is down, fails TLS, or serves a
#     different or older database. etrakit.oceansideca.org is that last case: it
#     answers, and it is a separate copy missing everything after BLDG26-1706;
#   - using anything but the first host goes to errors.jsonl and GlitchTip as an
#     `etrakit host` record, so a fallback is seen without failing the run;
#   - no host passing exits nonzero, which civic-pipeline sends to GlitchTip.

def _hosts(permit_config):
    """[(base_url, tls_name)] in the order to try them."""
    hosts = [(permit_config["base_url"].rstrip("/"), permit_config.get("tls_name"))]
    for m in permit_config.get("mirrors") or []:
        hosts.append((m["base_url"].rstrip("/"), m.get("tls_name")))
    return hosts


def _reference_permit(agency):
    """The newest stored permit, the one any genuine host must still return."""
    permits_dir = agency_data_dir(agency) / "permits"
    for path in sorted(permits_dir.glob("etrakit-permits-*.jsonl"), reverse=True):
        rows = [r for r in read_jsonl(path) if r.get("type") and r.get("applied")
                and re.fullmatch(r"[A-Z]+\d\d-\d+", r.get("permit_no", ""))]
        if rows:
            return max(rows, key=lambda r: int(r["permit_no"].rsplit("-", 1)[1]))
    return None


def _probe(session, base_url, ref):
    """None if this host is the live database, else why not."""
    try:
        if ref is None:
            # Nothing stored yet to compare against: only require a real eTRAKiT answer.
            fetch_permit(session, base_url, f"BLDG{date.today():%y}-0001")
            return None
        got = fetch_permit(session, base_url, ref["permit_no"])
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"[:200]
    if got is None:
        return f"does not have {ref['permit_no']}, our newest permit (an older copy)"
    if (got["type"], got["applied"]) != (ref["type"], ref["applied"]):
        return (f"{ref['permit_no']} is a different permit there "
                f"({got['type']}, {got['applied']}): a separate database")
    return None


# When no host qualifies, later eTRAKiT commands in the same run would each probe every
# host again: about 5 minutes apiece, six times a run, while Oceanside was down from
# 2026-12-08. The first command that finds every host down leaves this marker, and a
# command started within HOSTS_DOWN_TTL exits at once with the same code, so the phase
# still fails loudly. The next run (7 hours or more later) probes again.
HOSTS_DOWN_TTL = 2 * 3600


def _hosts_down_marker(agency):
    return agency_data_dir(agency) / "permits" / ".hosts-down"


def _connect(agency, permit_config, retry_500=True):
    """(session, base_url) for the first host that is the live database; else exit 1."""
    marker = _hosts_down_marker(agency)
    try:
        age = time.time() - marker.stat().st_mtime
    except OSError:
        age = None
    if age is not None and 0 <= age < HOSTS_DOWN_TTL:
        _exit_on_request_errors(f"{agency}: every eTRAKiT host was down {int(age // 60)} min ago "
                                f"({marker.read_text().strip()[:300]}); not probing again for "
                                f"{HOSTS_DOWN_TTL // 3600} h. To probe now: rm {marker}")
    ref = _reference_permit(agency)
    rejected = []
    for base_url, tls_name in _hosts(permit_config):
        # Probe without retrying 500s: the not-found page is a 500, and a stale copy
        # answering it must read as "an older copy", not as a retry error.
        probe = _make_session(retry_500=False, tls_name=tls_name)
        why = _probe(probe, base_url, ref)
        probe.close()
        if why is None:
            session = _make_session(retry_500=retry_500, tls_name=tls_name)
            if rejected:
                note = "; ".join(f"{u}: {w}" for u, w in rejected)
                print(f"  HOST: using {base_url}; skipped {note}", flush=True)
                log_failure(agency, "etrakit host", platform="etrakit",
                            error=f"using mirror {base_url}; skipped {note}"[:500])
            marker.unlink(missing_ok=True)
            return session, base_url
        rejected.append((base_url, why))
    why = "; ".join(f"{u}: {w}" for u, w in rejected)
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(why + "\n")
    except OSError:
        pass  # without the marker the next command probes again: slower, not wrong
    _exit_on_request_errors(f"{agency}: no eTRAKiT host is the live database: {why}")


# A scrape that stopped on request errors did not reach the frontier, so this
# run is missing whatever is past it. Exit nonzero so civic-pipeline records
# the phase as failed (errors.jsonl, an ERROR line, and a GlitchTip issue)
# instead of logging "done" over an outage, as it did for a week from
# 2026-11-24 when Oceanside's server began presenting another host's certificate.
EXIT_REQUEST_ERRORS = 1


def _exit_on_request_errors(what):
    print(f"ERROR: {what}", flush=True)
    sys.exit(EXIT_REQUEST_ERRORS)


# A partial failure is quiet by design: one timeout on one permit is routine and
# the next run retries it, because every command re-attempts what it failed on
# (fetch re-checks gaps, enrich and projects re-select unfinished records, refresh
# goes least-recently-checked first). The loss is an item that keeps failing.
# Replayed on 2026-11-27 over every Oceanside run in the logs (265 fetch, 470
# projects, 217 enrich, 44 refresh), with the wrong-cert week excluded: 3 runs
# in an ~11-run window would have fired once each for fetch, projects and enrich,
# every time for an item stuck across 3+ runs, and never for a one-off timeout.
PERSIST_RUNS = 3
PERSIST_DAYS = 7


def _request_error(agency, phase, item, exc, failed):
    """Record one failed request in errors.jsonl and remember it for this run."""
    log_failure(agency, f"etrakit {phase}", platform="etrakit", item=item,
                error=f"{type(exc).__name__}: {exc}"[:300])
    failed.append(item)


def persistent_failures(agency, phase, items, now=None):
    """Items from this run that also failed in enough recent runs to be a loss."""
    if not items:
        return []
    now = now or datetime.now()
    wanted = set(items)
    runs = {}
    try:
        with open(civic_utils.ERRORS_LOG) as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                    ts = datetime.fromisoformat(rec["ts"])
                except (ValueError, KeyError, TypeError):
                    continue
                if (rec.get("agency") == agency
                        and rec.get("phase") == f"etrakit {phase}"
                        and rec.get("item") in wanted
                        and now - ts < timedelta(days=PERSIST_DAYS)):
                    runs.setdefault(rec["item"], set()).add(rec.get("run_id"))
    except OSError:
        return []
    return sorted(i for i, r in runs.items() if len(r) >= PERSIST_RUNS)


def _finish(agency, phase, failed, outage=None):
    """Exit nonzero for an outage or for items failing run after run; else return."""
    stuck = persistent_failures(agency, phase, failed)
    problems = [outage] if outage else []
    if stuck:
        shown = ", ".join(stuck[:5]) + (f" and {len(stuck) - 5} more" if len(stuck) > 5 else "")
        problems.append(f"{len(stuck)} item(s) failed in {PERSIST_RUNS}+ runs in "
                        f"{PERSIST_DAYS} days: {shown}")
    if problems:
        _exit_on_request_errors(f"{agency} {phase}: " + "; ".join(problems))


def cmd_fetch(args):
    """Fetch building permits by enumerating permit numbers."""
    agencies = load_agencies(enabled_only=False)
    agency_slug = args.agency
    config = agencies.get(agency_slug)
    if not config or "permits" not in config:
        print(f"No permit config for agency '{agency_slug}'")
        sys.exit(1)

    permit_config = config["permits"]
    data_dir = agency_data_dir(agency_slug)
    permits_dir = data_dir / "permits"
    permits_dir.mkdir(parents=True, exist_ok=True)

    year = args.year
    yy = year % 100
    prefix = f"BLDG{yy:02d}-"
    max_seq = args.max_seq
    max_misses = args.max_misses

    out_file = permits_dir / f"etrakit-permits-{year}.jsonl"

    existing = []
    start_seq = 1
    if out_file.exists() and not args.full:
        with open(out_file) as f:
            for line in f:
                line = line.strip()
                if line:
                    existing.append(json.loads(line))
        if existing:
            max_existing = max(
                int(p["permit_no"].split("-")[1]) for p in existing
            )
            start_seq = max_existing + 1
            print(f"Resuming from {prefix}{start_seq:04d} ({len(existing)} existing permits)", flush=True)

    session, base_url = _connect(agency_slug, permit_config, retry_500=False)

    new_results = []
    stopped_on_errors = False
    failed = []
    misses = 0

    # Re-check numbering gaps below the frontier. eTRAKiT sometimes returns a
    # transient 500 for a real permit; incremental scans resume past the max,
    # so without this those permits are never fetched. Voided numbers stay as
    # gaps and cost one request per run each.
    if existing:
        have = {int(p["permit_no"].split("-")[1]) for p in existing
                if p["permit_no"].startswith(prefix)}
        gaps = sorted(set(range(1, start_seq)) - have)
        if gaps and len(gaps) <= MAX_GAP_RECHECK:
            print(f"Re-checking {len(gaps)} gap(s) below frontier...", flush=True)
            for n in gaps:
                permit_no = f"{prefix}{n:04d}"
                try:
                    p = fetch_permit(session, base_url, permit_no)
                except Exception as e:
                    print(f"  Gap {permit_no}: {e}", flush=True)
                    _request_error(agency_slug, "permits", permit_no, e, failed)
                    p = None
                if p:
                    new_results.append(p)
                    print(f"  Recovered {permit_no}", flush=True)
                time.sleep(args.delay)
        elif gaps:
            print(f"  {len(gaps)} gaps below frontier; over {MAX_GAP_RECHECK}, skipping re-check", flush=True)

    if start_seq > max_seq:
        print(f"Already scanned up to {prefix}{start_seq - 1:04d}, checking for new permits...")
        max_seq = start_seq + 200

    delay = args.delay
    print(f"Scanning eTRAKiT permits {prefix}{start_seq:04d} through {prefix}{max_seq:04d} (delay={delay}s)...", flush=True)

    # Two different stop conditions:
    #  - misses: eTRAKiT's own not-found page (see NOT_FOUND_MARKER). Numbers
    #    can have gaps, so tolerate max_misses in a row before concluding we
    #    are past the frontier.
    #  - errors: the request failed (timeout, connection reset, 502/503 after
    #    retries, a bad certificate) or the answer was neither a permit nor the
    #    not-found page. Errors are recorded per item, so a permit that keeps
    #    failing at the frontier alerts through _finish instead of hiding in
    #    the miss count. Bail after a few in a row rather than sleeping
    #    through 50 of them.
    MAX_CONSECUTIVE_ERRORS = 5
    consecutive_errors = 0
    for i in range(start_seq, max_seq + 1):
        permit_no = f"{prefix}{i:04d}"
        try:
            p = fetch_permit(session, base_url, permit_no)
        except Exception as e:
            _request_error(agency_slug, "permits", permit_no, e, failed)
            consecutive_errors += 1
            if consecutive_errors <= 3:
                print(f"  Error on {permit_no}: {e}", flush=True)
            if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                print(f"  Stopping at {permit_no} after {consecutive_errors} consecutive request errors", flush=True)
                stopped_on_errors = True
                break
            time.sleep(delay)
            continue

        consecutive_errors = 0
        if p:
            new_results.append(p)
            misses = 0
        else:
            misses += 1
            if misses > max_misses and i > start_seq + 50:
                print(f"  Stopping at {permit_no} after {max_misses} consecutive misses", flush=True)
                break

        time.sleep(delay)

        if i % 100 == 0:
            print(f"  ...{i}: {len(new_results)} new permits found", flush=True)
            time.sleep(3)

    all_results = existing + new_results
    write_jsonl(out_file, all_results)

    housing = [p for p in all_results if
               any(h in p["type"].upper() for h in ["DWELLING", "RESIDENTIAL", "SFR", "MULTI", "DUPLEX"])]

    print(f"\n{len(new_results)} new permits, {len(all_results)} total for {year}")
    print(f"{len(housing)} housing-related permits")

    type_counts = Counter(p["type"] for p in all_results)
    print("\nBy type:")
    for t, c in type_counts.most_common(15):
        print(f"  {t}: {c}")

    _finish(agency_slug, "permits", failed,
            f"{year} scan stopped on request errors before reaching the frontier"
            if stopped_on_errors else None)


def cmd_enrich(args):
    """Re-fetch housing permits with extended fields (contacts, site info, linked activities)."""
    agencies = load_agencies(enabled_only=False)
    agency_slug = args.agency
    config = agencies.get(agency_slug)
    if not config or "permits" not in config:
        print(f"No permit config for agency '{agency_slug}'")
        sys.exit(1)

    permit_config = config["permits"]
    data_dir = agency_data_dir(agency_slug)
    permits_dir = data_dir / "permits"

    year = args.year
    in_file = permits_dir / f"etrakit-permits-{year}.jsonl"
    if not in_file.exists():
        print(f"No permit data for {year}. Run fetch first.")
        sys.exit(1)

    permits = []
    with open(in_file) as f:
        for line in f:
            line = line.strip()
            if line:
                permits.append(json.loads(line))

    housing = [p for p in permits if p.get("type", "") in HOUSING_TYPES]
    if args.all_types:
        to_enrich = permits
    elif args.infill:
        to_enrich = [p for p in permits if p.get("type", "") in INFILL_TYPES]
    else:
        to_enrich = housing

    already_enriched = sum(1 for p in to_enrich if p.get("contacts") or p.get("linked_parent"))
    needs_enrichment = [p for p in to_enrich if not p.get("contacts") and not p.get("linked_parent")]

    print(f"Year {year}: {len(permits)} total, {len(housing)} housing, {already_enriched} already enriched")
    print(f"To enrich: {len(needs_enrichment)} permits")

    if not needs_enrichment:
        print("Nothing to enrich.")
        return

    batch_size = args.batch
    if batch_size > 0:
        needs_enrichment = needs_enrichment[:batch_size]
        print(f"Batch limited to {batch_size} permits")

    session, base_url = _connect(agency_slug, permit_config)
    permit_index = {p["permit_no"]: p for p in permits}
    enriched_count = 0
    failed = []

    for i, p in enumerate(needs_enrichment):
        permit_no = p["permit_no"]
        try:
            result = fetch_permit(session, base_url, permit_no, enrich=True)
        except Exception as e:
            _request_error(agency_slug, "enrich", permit_no, e, failed)
            print(f"  Error on {permit_no}: {e}", flush=True)
            time.sleep(5)
            continue

        if result:
            permit_index[permit_no] = {**permit_index[permit_no], **result}
            result = permit_index[permit_no]
            enriched_count += 1
            has_owner = bool(result.get("owner"))
            has_parent = bool(result.get("linked_parent"))
            has_apn = bool(result.get("apn"))
            if has_owner or has_parent or has_apn:
                extras = []
                if has_owner:
                    extras.append(f"owner={result['owner'][:30]}")
                if has_parent:
                    extras.append(f"parent={result['linked_parent']}")
                if has_apn:
                    extras.append(f"apn={result['apn']}")
                print(f"  {permit_no}: {', '.join(extras)}", flush=True)

        time.sleep(args.delay)

        if (i + 1) % 50 == 0:
            print(f"  ...{i + 1}/{len(needs_enrichment)}: {enriched_count} enriched", flush=True)
            time.sleep(2)

    all_results = [permit_index[p["permit_no"]] for p in permits]
    write_jsonl(in_file, all_results)

    print(f"\nEnriched {enriched_count} permits, wrote {len(all_results)} to {in_file}")

    _finish(agency_slug, "enrich", failed,
            f"{year}: all {len(failed)} requests failed"
            if failed and len(failed) == len(needs_enrichment) else None)


def backfill_candidates(permits, all_types=False, housing_only=False):
    """Permits to re-fetch for an APN: none yet, and not already checked."""
    if all_types:
        wanted = None
    elif housing_only:
        wanted = HOUSING_TYPES
    else:
        wanted = INFILL_TYPES
    return [p for p in permits
            if not p.get("apn") and not p.get("apn_checked")
            and (wanted is None or p.get("type", "") in wanted)]


def merge_into_file(path, updates):
    """Apply {permit_no: fields} to the year file as it is on disk now.

    The nightly pipeline writes these files while a long backfill runs, so the
    file is re-read at each checkpoint rather than overwritten with the copy
    read at start.
    """
    rows = read_jsonl(path)
    for r in rows:
        fields = updates.get(r.get("permit_no"))
        if fields:
            r.update({k: v for k, v in fields.items() if v or k not in r})
    write_jsonl(path, rows)


class PoliteDelay:
    """Delay between requests that backs off when the server struggles.

    Doubles (up to `cap`) after an error or a slow answer and relaxes back
    toward `base` after a run of quick ones. Jitter keeps the requests from
    landing on a fixed beat.
    """

    def __init__(self, base, cap=120.0, slow=8.0):
        self.base, self.cap, self.slow = base, cap, slow
        self.current = base
        self.streak = 0

    def record(self, seconds=None, error=False):
        if error or (seconds is not None and seconds > self.slow):
            self.current = min(self.current * 2, self.cap)
            self.streak = 0
        else:
            self.streak += 1
            if self.streak >= 20 and self.current > self.base:
                self.current = max(self.base, self.current / 2)
                self.streak = 0

    def wait(self):
        import random
        time.sleep(self.current * random.uniform(0.8, 1.3))


def cmd_backfill_apn(args):
    """Re-fetch permits missing APNs, merging the detail page into the record.

    2020-24 were scraped without the detail page, so most of their permits have
    no APN and cannot be placed. Every fetched permit is stamped apn_checked,
    so a stopped run resumes where it left off and a page that truly has no
    parcel is not fetched again. Stops on --max-hours or after 10 consecutive
    errors; the backoff in PoliteDelay is what keeps it from being blocked.
    """
    agencies = load_agencies(enabled_only=False)
    agency_slug = args.agency
    config = agencies.get(agency_slug)
    if not config or "permits" not in config:
        print(f"No permit config for agency '{agency_slug}'")
        sys.exit(1)

    permits_dir = agency_data_dir(agency_slug) / "permits"
    years = list(range(args.start_year, args.end_year + 1)) if not args.year else [args.year]
    deadline = time.time() + args.max_hours * 3600 if args.max_hours else None
    today = date.today().isoformat()

    session, base_url = _connect(agency_slug, config["permits"])
    delay = PoliteDelay(args.delay)
    failed = []
    total_backfilled = 0
    stopped = None

    for year in years:
        in_file = permits_dir / f"etrakit-permits-{year}.jsonl"
        if not in_file.exists() or stopped:
            continue
        candidates = backfill_candidates(read_jsonl(in_file), args.all_types, args.housing_only)
        if args.batch > 0:
            candidates = candidates[:args.batch]
        print(f"{year}: {len(candidates)} permits need an APN", flush=True)

        updates = {}
        backfilled = 0
        consecutive_errors = 0
        for i, p in enumerate(candidates):
            if deadline and time.time() > deadline:
                stopped = f"--max-hours {args.max_hours} reached"
                break
            permit_no = p["permit_no"]
            started = time.time()
            try:
                result = fetch_permit(session, base_url, permit_no, enrich=True)
                consecutive_errors = 0
                delay.record(time.time() - started)
            except Exception as e:
                _request_error(agency_slug, "backfill-apn", permit_no, e, failed)
                consecutive_errors += 1
                delay.record(error=True)
                print(f"  Error on {permit_no}: {e} (delay now {delay.current:.0f}s)", flush=True)
                if consecutive_errors >= 10:
                    stopped = f"{consecutive_errors} consecutive errors"
                    break
                delay.wait()
                continue

            if result:
                result["apn_checked"] = today
                updates[permit_no] = result
                if result.get("apn"):
                    backfilled += 1
            delay.wait()

            if (i + 1) % 100 == 0:
                print(f"  ...{i + 1}/{len(candidates)}: {backfilled} APNs found, "
                      f"delay {delay.current:.1f}s", flush=True)
                merge_into_file(in_file, updates)
                updates = {}

        merge_into_file(in_file, updates)
        print(f"  {year}: backfilled {backfilled} APNs", flush=True)
        total_backfilled += backfilled

    print(f"\nTotal: {total_backfilled} APNs backfilled")
    if stopped and "errors" in stopped:
        _exit_on_request_errors(f"backfill-apn stopped early: {stopped}; rerun to resume")
    if stopped:
        print(f"Stopped: {stopped}; rerun to resume.")


def cmd_projects(args):
    """Fetch planning projects by enumerating known prefixes."""
    agencies = load_agencies(enabled_only=False)
    agency_slug = args.agency
    config = agencies.get(agency_slug)
    if not config or "permits" not in config:
        print(f"No permit config for agency '{agency_slug}'")
        sys.exit(1)

    permit_config = config["permits"]
    data_dir = agency_data_dir(agency_slug)
    permits_dir = data_dir / "permits"
    permits_dir.mkdir(parents=True, exist_ok=True)

    year = args.year
    yy = year % 100
    out_file = permits_dir / f"etrakit-projects-{year}.jsonl"

    existing = {}
    if out_file.exists() and not args.full:
        with open(out_file) as f:
            for line in f:
                if line.strip():
                    p = json.loads(line)
                    existing[p["project_no"]] = p
        if existing:
            print(f"Loaded {len(existing)} existing projects for {year}")

    session, base_url = _connect(agency_slug, permit_config)
    prefixes = args.prefixes.split(",") if args.prefixes else PROJECT_PREFIXES

    all_project_nos = []
    search_errors = 0
    failed = []
    for pfx in prefixes:
        search_prefix = f"{pfx}{yy:02d}-"
        try:
            proj_nos = search_project_numbers(session, base_url, search_prefix)
        except Exception as e:
            _request_error(agency_slug, "projects", search_prefix, e, failed)
            search_errors += 1
            print(f"  Error searching {search_prefix}: {e}", flush=True)
            proj_nos = []
        if proj_nos:
            print(f"  {search_prefix}: {len(proj_nos)} projects found")
        all_project_nos.extend(proj_nos)
        time.sleep(0.3)

    new_nos = [pno for pno in all_project_nos if pno not in existing]
    print(f"\nTotal: {len(all_project_nos)} projects, {len(new_nos)} new to fetch")

    new_results = {}
    for i, pno in enumerate(new_nos):
        try:
            detail = fetch_project(session, base_url, pno)
        except Exception as e:
            _request_error(agency_slug, "projects", pno, e, failed)
            print(f"  Error on {pno}: {e}", flush=True)
            time.sleep(5)
            continue

        if detail:
            new_results[pno] = detail
            print(f"  {pno:16s}  {detail['type']:25s}  {detail['status']:20s}  {detail['address'][:30]:30s}  {detail['description'][:40]}", flush=True)

        time.sleep(args.delay)

        if (i + 1) % 50 == 0:
            print(f"  ...{i + 1}/{len(new_nos)} fetched", flush=True)
            time.sleep(2)

    merged = {**existing, **new_results}
    write_jsonl(out_file, [merged[pno] for pno in sorted(merged)])

    print(f"\n{len(new_results)} new projects, {len(merged)} total for {year}")

    type_counts = Counter(p["type"] for p in merged.values())
    print("\nBy type:")
    for t, c in type_counts.most_common():
        print(f"  {t}: {c}")

    _finish(agency_slug, "projects", failed,
            f"{year}: every prefix search failed ({search_errors})"
            if search_errors == len(prefixes) else None)


def _refresh_candidates(records, key, terminal, housing_first):
    """Open records ordered so the least recently checked go first."""
    open_recs = [r for r in records if r.get("status", "") not in terminal]
    def sort_key(r):
        housing = r.get("type", "") in HOUSING_TYPES if housing_first else False
        return (r.get("status_checked", ""), not housing, r.get(key, ""))
    return sorted(open_recs, key=sort_key)


def cmd_refresh(args):
    """Re-check status of open permits and projects.

    fetch/projects only add new numbers, so without this a permit keeps the
    status it had on first sight (usually RECEIVED). Each run re-fetches up to
    --batch open records per kind, least recently checked first, and merges
    the basic fields into the stored record (enrichment fields are kept).
    Status changes are appended to status_history.
    """
    agencies = load_agencies(enabled_only=False)
    config = agencies.get(args.agency)
    if not config or "permits" not in config:
        print(f"No permit config for agency '{args.agency}'")
        sys.exit(1)
    permits_dir = agency_data_dir(args.agency) / "permits"
    this_year = datetime.now().year
    years = list(range(this_year - args.years + 1, this_year + 1))
    today = date.today().isoformat()

    kinds = []
    if not args.projects_only:
        kinds.append(("permit", "permit_no", "etrakit-permits-{}.jsonl", fetch_permit,
                      TERMINAL_PERMIT_STATUSES, True))
    if not args.permits_only:
        kinds.append(("project", "project_no", "etrakit-projects-{}.jsonl", fetch_project,
                      TERMINAL_PROJECT_STATUSES, False))

    session, base_url = _connect(args.agency, config["permits"])
    stopped = []
    failed = []
    for kind, key, pattern, fetcher, terminal, housing_first in kinds:
        files = {y: permits_dir / pattern.format(y) for y in years}
        data = {y: read_jsonl(f) for y, f in files.items()}
        pool = [(y, r) for y, rows in data.items()
                for r in _refresh_candidates(rows, key, terminal, housing_first)]
        pool.sort(key=lambda yr: (yr[1].get("status_checked", ""), yr[0]))
        batch = pool[:args.batch] if args.batch else pool
        print(f"Refreshing {len(batch)} of {len(pool)} open {kind}s ({years[0]}-{years[-1]})...", flush=True)

        changed = 0
        errors = 0
        consecutive_errors = 0
        dirty = set()
        transitions = Counter()
        for i, (year, rec) in enumerate(batch):
            num = rec[key]
            try:
                fresh = fetcher(session, base_url, num)
                consecutive_errors = 0
            except Exception as e:
                _request_error(args.agency, "refresh", num, e, failed)
                errors += 1
                consecutive_errors += 1
                if errors <= 3:
                    print(f"  Error on {num}: {e}", flush=True)
                if consecutive_errors >= 10:
                    print(f"  Stopping: {consecutive_errors} consecutive errors (site may be down)", flush=True)
                    stopped.append(kind)
                    break
                time.sleep(5)
                continue

            if fresh:
                old_status = rec.get("status", "")
                new_status = fresh.get("status", "")
                rec.update({k: v for k, v in fresh.items() if v or k not in rec})
                if new_status and new_status != old_status:
                    rec.setdefault("status_history", []).append(
                        {"date": today, "from": old_status, "to": new_status})
                    transitions[f"{old_status or '(blank)'} -> {new_status}"] += 1
                    changed += 1
                rec["status_checked"] = today
                dirty.add(year)
            time.sleep(args.delay)

            if (i + 1) % 100 == 0:
                print(f"  ...{i + 1}/{len(batch)}: {changed} changed", flush=True)
                for y in dirty:
                    write_jsonl(files[y], data[y])

        for y in dirty:
            write_jsonl(files[y], data[y])
        print(f"  {kind}s: {changed} status changes, {errors} errors", flush=True)
        for t, n in transitions.most_common():
            print(f"    {t}: {n}", flush=True)

    _finish(args.agency, "refresh", failed,
            f"stopped on request errors ({', '.join(stopped)})" if stopped else None)


def main():
    parser = argparse.ArgumentParser(description="eTRAKiT permit and project scraper")
    sub = parser.add_subparsers(dest="command")

    fetch_p = sub.add_parser("fetch", help="Scan for new permits")
    fetch_p.add_argument("--agency", default="oceanside", help="Agency slug from agencies.yaml")
    fetch_p.add_argument("--year", type=int, default=datetime.now().year, help="Year to scan")
    fetch_p.add_argument("--max-seq", type=int, default=5000, help="Max permit sequence number")
    fetch_p.add_argument("--max-misses", type=int, default=50, help="Stop after N consecutive misses")
    fetch_p.add_argument("--full", action="store_true", help="Full rescan (ignore existing)")
    fetch_p.add_argument("--delay", type=float, default=1.0, help="Seconds between requests")

    enrich_p = sub.add_parser("enrich", help="Re-fetch permits with extended fields")
    enrich_p.add_argument("--agency", default="oceanside", help="Agency slug")
    enrich_p.add_argument("--year", type=int, default=datetime.now().year, help="Year to enrich")
    enrich_p.add_argument("--batch", type=int, default=0, help="Max permits to enrich (0=all)")
    enrich_p.add_argument("--infill", action="store_true", help="Enrich infill/new construction types (housing + commercial + TI + demo)")
    enrich_p.add_argument("--all-types", action="store_true", help="Enrich all types")
    enrich_p.add_argument("--delay", type=float, default=1.0, help="Seconds between requests")

    proj_p = sub.add_parser("projects", help="Fetch planning projects by prefix enumeration")
    proj_p.add_argument("--agency", default="oceanside", help="Agency slug")
    proj_p.add_argument("--year", type=int, default=datetime.now().year, help="Year to scan")
    proj_p.add_argument("--full", action="store_true", help="Full rescan (ignore existing)")
    proj_p.add_argument("--prefixes", type=str, default="", help="Comma-separated prefixes (default: all)")
    proj_p.add_argument("--delay", type=float, default=1.0, help="Seconds between requests")

    bfill_p = sub.add_parser("backfill-apn", help="Re-fetch permits missing APNs")
    bfill_p.add_argument("--agency", default="oceanside", help="Agency slug")
    bfill_p.add_argument("--year", type=int, default=0, help="Specific year (default: all years)")
    bfill_p.add_argument("--start-year", type=int, default=2020, help="Start year for range")
    bfill_p.add_argument("--end-year", type=int, default=datetime.now().year, help="End year for range")
    bfill_p.add_argument("--batch", type=int, default=0, help="Max permits per year (0=all)")
    bfill_p.add_argument("--housing-only", action="store_true", help="Only backfill housing types")
    bfill_p.add_argument("--all-types", action="store_true", help="Every permit type, not just infill")
    bfill_p.add_argument("--max-hours", type=float, default=0, help="Stop after this long (0=no limit)")
    bfill_p.add_argument("--delay", type=float, default=1.5, help="Base seconds between requests")

    ref_p = sub.add_parser("refresh", help="Re-check status of open permits and projects")
    ref_p.add_argument("--agency", default="oceanside", help="Agency slug")
    ref_p.add_argument("--years", type=int, default=2, help="Number of years back including current (default 2)")
    ref_p.add_argument("--batch", type=int, default=300, help="Max records per kind per run (0=all)")
    ref_p.add_argument("--delay", type=float, default=1.5, help="Seconds between requests")
    ref_p.add_argument("--permits-only", action="store_true")
    ref_p.add_argument("--projects-only", action="store_true")

    args = parser.parse_args()

    # One id for this whole process. civic-pipeline exports it; outside the
    # pipeline run_id() mints a new one per call, which would count one ad-hoc
    # run as many in persistent_failures.
    os.environ.setdefault("WATCHDOG_RUN_ID", civic_utils.run_id())

    if args.command == "refresh":
        cmd_refresh(args)
    elif args.command == "fetch":
        cmd_fetch(args)
    elif args.command == "enrich":
        cmd_enrich(args)
    elif args.command == "projects":
        cmd_projects(args)
    elif args.command == "backfill-apn":
        cmd_backfill_apn(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
