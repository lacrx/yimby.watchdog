"""Repair the two things automatic captions get wrong that extraction depends on.

Why (2026-12-19): YouTube's automatic captions for Oceanside agreed with Whisper on
90-94% of words, but not on what the extraction reads most. In 204 meetings, 644 of
967 "motion approved" announcements had a count no model or fact check can read
("5 Z", "five zero", "5.0", "50."). Names outside the common ones drift: Figueroa
became "Figureroa", Keim "Kim". The fact check then failed a correctly named
position, because the garbled caption did not contain the surname.

Two text rules, no model:
  - A word right after a title (council member, mayor, commissioner, ...) that is
    close to a surname on that board's roster (figures/known_figures in config,
    matched by agency_group) becomes that surname. Only after a title, so a plain
    "not" or "kim" elsewhere is left alone. Mr/Ms are not titles here: they also
    name staff and speakers ("Mr Kim", the applicant).
  - The count after "motion approved/passes/carries/fails" becomes "Y-N" when it
    reads unambiguously as one: "5 Z", "five zero", "5.0", "50", "4 1". "401"
    (4-0-1 or 4-1?) is left as said; the minutes carry those.
"""

import difflib
import json
import re
from functools import lru_cache

TITLE_RE = re.compile(
    r"\b(council ?members?|deputy mayor|mayor pro tem|mayor|vice chair|chair(?:man|woman)?|"
    r"commissioners?|board members?|supervisors?)\.?,?\s+"
    r"([A-Za-z][A-Za-z-]*)", re.IGNORECASE)  # "Mr"/"Ms" are also staff and public: not used
# Words a caption puts after a title that are never a name: "Mayor is", "Council member here".
NOT_NAMES = {"and", "the", "is", "here", "present", "absent", "yes", "no", "aye", "nay",
             "please", "thank", "thanks", "so", "um", "uh", "to", "for", "of", "has", "was",
             "will", "would", "said", "says", "asked", "can", "may", "you", "we"}
MIN_RATIO = 0.8

MOTION_RE = re.compile(
    r"\b(motion (?:is )?(?:approved|approve|approv|passes|passed|carries|carried|fails|failed)"
    r"[,.]?\s+)(\S+)(\s+\S+)?", re.IGNORECASE)
NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
ZERO = {"z", "zero", "oh", "o", "0", "nothing"}


def roster(figures, agency_slug):
    """{"council" | "commission" | ...: surnames} for the agency's known figures.

    The board comes from agency_group ("oceanside-council", "oceanside-planning"),
    so a commissioner title is matched only against the planning commission.
    """
    out = {}
    for f in (figures or {}).values():
        if not isinstance(f, dict) or not agency_slug:
            continue
        city, _, board = str(f.get("agency_group", "")).partition("-")
        if city != agency_slug.split("_")[0]:
            continue
        full = re.sub(r"[\"(].*?[\")]", " ", str(f.get("full_name", ""))).split()
        if full:
            out.setdefault("commission" if board == "planning" else board or "council", set()).add(full[-1])
    return {k: sorted(v) for k, v in sorted(out.items())}


def _board(title):
    t = title.lower()
    return "commission" if t.startswith(("commission", "chair", "vice chair")) else "council"


def _shape(word):
    """A surname's consonant shape: leading vowels, then vowels, y and h dropped.

    Captions keep the consonants of a name and lose its vowels: Keim comes out as
    "Kime" (28 times after a title in Oceanside's captions) and "Akeem", which
    difflib scores 0.5 and 0.67, under MIN_RATIO. All three reduce to "km".
    """
    w = re.sub(r"^[aeiou]+", "", word.lower())
    return re.sub(r"[aeiouyh]", "", w)


def fix_names(text, boards):
    if not boards:
        return text

    def repl(m):
        word = m.group(2)
        w = word.lower()
        names = boards.get(_board(m.group(1))) or []
        lower = {s.lower(): s for s in names}
        if not lower or w in lower or len(w) < 3 or w in NOT_NAMES:
            return m.group(0)
        best = max(lower, key=lambda s: difflib.SequenceMatcher(None, w, s).ratio())
        if difflib.SequenceMatcher(None, w, best).ratio() < MIN_RATIO:
            # Fallback: the same consonant shape as exactly one name on the board,
            # and a shape of at least two letters, so "Kim" for Keim but never a
            # one-consonant word.
            shape = _shape(w)
            same = [s for s in lower if _shape(s) == shape]
            if len(shape) < 2 or len(same) != 1:
                return m.group(0)
            best = same[0]
        return m.group(0)[:m.start(2) - m.start(0)] + lower[best]
    return TITLE_RE.sub(repl, text)


def all_names(boards):
    return sorted({n for v in boards.values() for n in v})


def _num(tok):
    tok = tok.lower()
    if tok.isdigit() and len(tok) == 1:
        return int(tok)
    return NUM.get(tok)


def _tally(first, second):
    """(yes, no, used_second) for an unambiguous count, else None."""
    a = first.strip(".,;:!?").lower()
    b = (second or "").strip().strip(".,;:!?").lower()
    if re.fullmatch(r"\d\s*[-–]\s*\d", a):
        return None  # already readable
    m = re.fullmatch(r"(\d)\.(\d)", a) or re.fullmatch(r"(\d)(\d)", a)
    if m:
        y, n = int(m.group(1)), int(m.group(2))
        return (y, n, False) if y >= n and y + n <= 9 else None
    a = a.rstrip("-–")
    if a == "for" and b in ZERO:  # "approved for zero"; "approved for one year" is not a count
        return 4, 0, True
    y = _num(a)
    if y is None:
        return None
    n = 0 if b in ZERO else _num(b)
    if n is None or n > y:
        return None
    return y, n, True


def fix_votes(text):
    def repl(m):
        got = _tally(m.group(2), m.group(3))
        if not got:
            return m.group(0)
        y, n, used = got
        # Keep the sentence's own punctuation: "for zero." -> "4-0."
        end = m.group(3) if used else m.group(2)
        punct = re.search(r"[.,;:!?]*$", (end or "")).group(0)
        tail = punct if used else punct + (m.group(3) or "")
        return f"{m.group(1)}{y}-{n}{tail}"
    return MOTION_RE.sub(repl, text)


def clean_text(text, boards):
    return fix_votes(fix_names(text, boards))


MODEL_NOTE = ("This transcript is the video host's automatic captions, not a clerk's record. "
              "Names and numbers may be misheard. Use the names in known_officials when "
              "a garbled name is clearly one of them. Record a vote only when the count is clear.")


@lru_cache(maxsize=1)
def _caption_ids(state_file):
    try:
        with open(state_file) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return frozenset()
    return frozenset(k for k, v in state.items() if isinstance(v, dict) and v.get("status") == "ok")


def is_caption(meeting_id, state_file):
    """Whether this transcript came from fetch_captions (Whisper output is left alone)."""
    return meeting_id in _caption_ids(str(state_file))


def prepare(text, agency_slug, figures):
    """(cleaned text, roster names) for a caption transcript. Callers add caption_context."""
    boards = roster(figures, agency_slug)
    return clean_text(text, boards), all_names(boards)
