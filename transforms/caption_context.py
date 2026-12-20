"""What a clerk would know when reading an automatic-caption transcript.

Why (2026-12-20): captions mishear by sound ("Obama" for Balma, "for zero" for
4-0, "Joyce Snow" for "Joyce, no"). A sound-alike fix only reaches names right
after a title. A reader who knows the meeting does better by inference: the
agenda says what item 11 is and who the contractor was, the roster says who
sits on this body and in what role that year, and the rules of a vote say a
lone name after "4-1" is the no vote. This module gathers that context for the
extraction prompt. It reads only files already on disk; no model calls.
"""

import re
from pathlib import Path

# An item and its wrapped lines, up to a blank line or the next numbered item.
AGENDA_ITEM_RE = re.compile(
    r"^[ \t]{0,8}(\d{1,2}[A-Z]?)\.[ \t]+(\S[^\n]{8,}(?:\n(?![ \t]{0,8}\d{1,2}[A-Z]?\.[ \t])[ \t]*\S[^\n]*){0,3})",
    re.MULTILINE)
# San Diego: "Item 202:" on its own line, the title on the next.
SD_ITEM_RE = re.compile(r"^Item (S?\d{1,3}[A-Z]?):\s*\n([^\n]{8,})", re.MULTILINE)
STAFF_RE = re.compile(r"^(city council|harbor|cdc|opfa|[/ ])+:\s*|staff recommends that the \w+(?: \w+)? |\b\d{2}-\d{4}\b",
                      re.IGNORECASE)
MAX_ITEMS = 60
ITEM_CHARS = 160

RULES = (
    "Read it as the clerk would, using the agenda and roster above. "
    "Infer what a misheard word must be from context, not from its sound alone: "
    "an item or firm named in the agenda, an official on the roster. "
    "Vote counts: 'for zero' or 'four oh' is 4-0; '401' is 4-0-1 or 4-1, so look at what follows; "
    "a name said right after a split count is how that member voted ('4-1, Joyce no'). "
    "Ayes plus noes cannot exceed the members present at the roll call. "
    "If the count is not said ('motion carries'), give the result with no count. "
    "Use an item number from the agenda when the item can be identified."
)


def agenda_items(text):
    """[(number, first words)] of an agenda's numbered items, in order, first seen wins."""
    seen, out = set(), []
    for num, rest in AGENDA_ITEM_RE.findall(text or "") + SD_ITEM_RE.findall(text or ""):
        if num in seen:
            continue
        seen.add(num)
        title = " ".join(STAFF_RE.sub("", " ".join(rest.split())).split())
        out.append(f"{num}. {title[:ITEM_CHARS]}")
        if len(out) >= MAX_ITEMS:
            break
    return out


def find_agenda(docs_dir, meeting_id):
    """The meeting's own agenda text file, preferring '{id}-agenda.txt'."""
    d = Path(docs_dir)
    exact = d / f"{meeting_id}-agenda.txt"
    if exact.is_file():
        return exact
    hits = sorted(p for p in d.glob(f"{meeting_id}-*.txt")
                  if "agenda" in p.name.lower() and "packet" not in p.name.lower())
    return hits[0] if hits else None


def officials(figures, agency_slug):
    """["Esther Sanchez: Mayor (Council Member 2012-2020, Mayor 2020-present)", ...]."""
    out = []
    city = (agency_slug or "").split("_")[0]
    for f in (figures or {}).values():
        if not isinstance(f, dict) or not city:
            continue
        if str(f.get("agency_group", "")).partition("-")[0] != city:
            continue
        line = f"{f.get('full_name')}: {f.get('title') or 'member'}"
        if f.get("terms"):
            line += f" ({f['terms']})"
        board = str(f.get("agency_group", "")).partition("-")[2]
        out.append(f"{line} [{board}]" if board else line)
    return sorted(out)


def context(meeting_id, agency_slug, docs_dir, figures):
    """Extra meeting metadata for a caption transcript; empty parts are left out."""
    out = {}
    agenda = find_agenda(docs_dir, meeting_id) if docs_dir else None
    if agenda:
        items = agenda_items(agenda.read_text(errors="replace"))
        if items:
            out["agenda_items"] = items
    people = officials(figures, agency_slug)
    if people:
        out["officials"] = people
    out["how_to_read"] = RULES
    return out
