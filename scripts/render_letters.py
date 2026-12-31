#!/usr/bin/env python3
"""render_letters.py: render the Federal Comment Letter Program surfaces from one registry.

tokenization.systems commits fully-rendered static HTML and uses NO Liquid templating
(see _config.yml), so the letters index, the outcome ledger and the recommendation index
cannot be templates. This generator is the letters analog of render_home_stats.py: the
facts live in ONE file, scripts/letters_registry.json (one record per letter, one record
per proceeding, the watch list), and this script stamps them into marker-delimited
regions of the served pages. Author workflow when a letter is filed, a comment period
closes, a final rule issues or a recommendation is adopted:

    1. edit scripts/letters_registry.json
    2. python3 scripts/render_letters.py --write   (or: npm run build:letters)
    3. commit the registry + the regenerated pages, deploy

Generated surfaces (each bounded by
    <!-- letters:<name> START (...) -->  ...  <!-- letters:<name> END -->
except the feed, which is generated whole):

    letters/index.html
        summary            the meta strip under the H1 (dates, recommendation count)
        toolbar            filter chips (agency, cycle, framework, status), order and
                           view toggles; chip counts come from the registry
        index              the cards grid AND the list table, newest first
        outcomes           "Outcomes so far": one row per proceeding, plus next dates
        collection-jsonld  the CollectionPage ItemList
    letters/<slug>/index.html (every letter page)
        status-badge       the status chip inside the bottom "Docket and status" block
        outcome            condensed status under that heading: as-of date, recommendation
                           disposition, cross-references; a long note folds. A letter whose record
                           holds `corrections` ends it with a folded list of what the letter
                           got wrong and what is right (gen_corrections)
        official-references
                           a collapsed block holding the letter's docket, RIN, Federal
                           Register citation and posted comment id: the one place on a
                           letter page where those numbers are visible text
        related            the Related cards (supplements, same proceeding, same cycle,
                           every paper the registry lists)

    Hand-authored letter-page order (the markers above are stamped into it; --check
    refuses a page that drifts): docket summary, macro context, thesis, then the
    recommendations and the rest of the analysis, then a condensed docket-and-status
    block (metadata strip, filing note, status badge, outcome). The hub reads the
    same way: docket summary and macro context, the letter cards, what the program
    established, then docket details and status folded at the bottom.
        (in place)         a status chip on each recommendation <li id="rec-N"> whose
                           status is not "pending"; removed again when it is
        (in place)         the date chip under the breadcrumb (the first badge in the
                           paper-badges row), written "Filed <date>" from the registry
    letters/recommendations/index.html
        recommendations    every recommendation in one filterable table
        recs-jsonld        the page's ItemList
    letters/feed.xml       Atom feed of the series (whole file)
    letters/letters.json   machine-readable export of the registry: letters, proceedings,
                           watch list (whole file; linked from /data/)
    letters/recommendations.csv
                           every recommendation as one CSV row (whole file; linked from /data/)
    trackers/genius-act/index.html
        tracker            the GENIUS Act rulemaking tracker: one row per implementing
                           rulemaking, from the genius-cycle proceedings plus the
                           registry's trackers.genius-act.actions (rulemakings the program
                           did not comment on)
        tracker-jsonld     the page's ItemList
    trackers/genius-act/genius-act.json
                           the same rows as JSON (whole file)
    script.js (marker comments in the JavaScript form)
        explorer-agencies, explorer-frameworks, explorer-cycles
                           the letters hub explorer's summary tiles and rows
        explorer-topics, explorer-recs-agencies
                           the recommendation index explorer's summary tiles and rows
    index.html (the homepage)
        home-latest        the "Latest:" line under "Regulatory engagement", from the newest federal
                           letter's home_latest text ([label](/path/) becomes a link, a right arrow is
                           written &rarr;). The newest letter must carry the text and link its own page,
                           so a letter added without its homepage line fails --check, and the line moves
                           in the same render as the letter count

Modes:
    --check   (default) verify every generated surface matches what the registry would
              generate, and that the registry agrees with the pages it describes (filed
              date, recommendation ids). It also refuses a framework key missing from the
              frameworks map (a topic such as "measurement" is not a framework), a letter
              that applies a framework without listing its defining paper (framework_papers:
              CLII is defined in Routing the Dollar, MVEP in the MVEP paper), an internal
              paper id such as "(A2)" in a paper label or a letter page's framework and paper
              tags, and tags that do not link every paper the registry lists. Exit 1 on
              drift; exit 2 if the guard itself cannot run. Wired into CI (build-deploy.yml).
    --write   regenerate every surface in place.
    --selftest
              prove each frameworks-and-papers check fires on a synthetic bad case (and
              stays quiet on a good one and on a section reference such as "3(a)").

Identifiers (dockets, RINs, file numbers, Federal Register and CFR citations, section and
rule numbers, agency codes) are not reader text on the generated surfaces. They live in the
registry as data, in the machine-readable exports, in link title attributes, in the
data-identifiers attribute the page searches read, and in each letter page's collapsed
Official references block. --check refuses an identifier in generated visible text.
scripts/plain_language_glossary.json says what each one means.

Resolves the tree from cwd (falling back to the script's clone), so it runs from
either clone. Depends only on the stdlib.
"""
import argparse
import csv
import difflib
import io
import html
import json
import os
import re
import subprocess
import sys

REGISTRY_REL = os.path.join("scripts", "letters_registry.json")
HUB_REL = os.path.join("letters", "index.html")
RECS_REL = os.path.join("letters", "recommendations", "index.html")
FEED_REL = os.path.join("letters", "feed.xml")
LETTERS_JSON_REL = os.path.join("letters", "letters.json")
RECS_CSV_REL = os.path.join("letters", "recommendations.csv")
TRACKER_REL = os.path.join("trackers", "genius-act", "index.html")
TRACKER_JSON_REL = os.path.join("trackers", "genius-act", "genius-act.json")
HOME_REL = "index.html"
# A link inside a letter's home_latest text: [label](/site/path/). Only site-relative paths become links.
HOME_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((/[^)\s]*)\)")
SITE = "https://tokenization.systems"
START_TMPL = ("<!-- letters:{name} START (generated from scripts/letters_registry.json;"
              " edit the registry, then: python3 scripts/render_letters.py --write) -->")
END_TMPL = "<!-- letters:{name} END -->"

AGENCY_ORDER = ["OCC", "FDIC", "FinCEN", "Treasury", "IRS", "NCUA", "Federal Reserve", "SEC", "CFTC", "CFPB", "Joint", "FSB", "ESMA", "Finance Canada", "Bank of England"]


def check_agencies_listed(letters, order):
    """A letter whose agency is not in AGENCY_ORDER gets no Agency filter chip on the hub or the recommendation
    index, and nothing else says so: the IRS letter of 2026-11-23 rendered without one. Pure, for --selftest."""
    return [f"registry: No. {l.get('number')} ({l['slug']}) has agency {l['agency']!r}, which is not in AGENCY_ORDER "
            "in scripts/render_letters.py, so its letters get no Agency filter chip; add it there"
            for l in letters if l["agency"] not in order]
STATE_LABEL = {"open": "Comment period open", "closed-pending": "Final action pending",
               "final": "Final action issued", "closed": "Closed, no decision due", "withdrawn": "Withdrawn"}
STATE_CLASS = {"open": "open", "closed-pending": "pending", "final": "final", "closed": "closed", "withdrawn": "withdrawn"}
REC_STATUS_LABEL = {"not-assessed": "Not yet assessed", "pending": "Pending", "adopted": "Adopted", "partly-adopted": "Partly adopted",
                    "not-adopted": "Not adopted", "noted": "Noted"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
         9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen",
         15: "fifteen", 16: "sixteen", 17: "seventeen", 18: "eighteen", 19: "nineteen",
         20: "twenty", 21: "twenty-one", 22: "twenty-two", 23: "twenty-three", 24: "twenty-four",
         25: "twenty-five", 26: "twenty-six", 27: "twenty-seven", 28: "twenty-eight",
         29: "twenty-nine", 30: "thirty"}


# ----------------------------------------------------------------------------- helpers
def repo_root():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    for cwd in (os.getcwd(), script_dir):
        try:
            out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                                 capture_output=True, text=True, cwd=cwd)
            if out.returncode == 0 and out.stdout.strip():
                root = out.stdout.strip()
                if os.path.isfile(os.path.join(root, REGISTRY_REL)):
                    return root
        except Exception:
            pass
    return os.path.dirname(script_dir)


def esc(s):
    return html.escape("" if s is None else str(s), quote=False)


def attr(s):
    return html.escape("" if s is None else str(s), quote=True)


def word(n):
    return WORDS.get(n, str(n))


def title_attr(text):
    """A hover title for a link: where an identifier stays once it leaves the visible text."""
    return f' title="{attr(text)}"' if text else ""


def source_link(s, label=None):
    """A source link: readable words as its text, the record's number (if any) in its hover title."""
    return (f'<a href="{attr(s["url"])}" target="_blank" rel="noopener noreferrer"'
            f'{title_attr(s.get("ref"))}>{esc(label or s["title"])}</a>')


def cite_variants(cite):
    """A Federal Register citation in both spellings, so a search for either finds it."""
    mm = re.fullmatch(r"(\d+) (?:Fed\. Reg\.|FR) (\d+)", cite or "")
    if mm:
        return [f"{mm.group(1)} Fed. Reg. {mm.group(2)}", f"{mm.group(1)} FR {mm.group(2)}"]
    return [cite] if cite else []


def unique(items):
    seen, out = set(), []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def proceeding_identifiers(p):
    """Every number a reader might search a proceeding by (registry data, never visible text)."""
    out = [part.strip() for part in (p.get("identifier") or "").split(";")]
    out += cite_variants(p.get("fr"))
    if p.get("fr_doc"):
        out.append(f"FR Doc {p['fr_doc']}")
    if p.get("cfr"):
        out.append(p["cfr"])
    out += p.get("also_identifiers") or []
    out += p.get("search_terms") or []
    fa = (p.get("outcome") or {}).get("final_action") or {}
    if fa.get("ref"):
        out += [part.strip() for part in fa["ref"].split(";")]
        out += cite_variants(fa.get("citation"))
    return unique(out)


def letter_identifiers(l):
    d = l["docket"]
    out = [d.get("label"), f"RIN {d['rin']}" if d.get("rin") else None, *cite_variants(d.get("fr_citation")),
           d.get("comment_id"), d.get("tracking_number")]
    return unique(out + proceeding_identifiers(l["_proc"]))


def proceeding_hover(p):
    """The numbers that used to sit under a proceeding's name, for the title of its link."""
    return "; ".join(unique([p.get("identifier"), p.get("fr")]))


def fmt_date(iso):
    if not iso:
        return ""
    parts = iso.split("-")
    if len(parts) == 2:
        return f"{MONTHS[int(parts[1]) - 1]} {int(parts[0])}"
    y, m, d = (int(p) for p in parts)
    return f"{MONTHS[m - 1]} {d}, {y}"


def fmt_range(a, b):
    if a and b and a[:4] == b[:4]:
        ya, ma, da = (int(p) for p in a.split("-"))
        return f"{MONTHS[ma - 1]} {da} to {fmt_date(b)}"
    if a and b:
        return f"{fmt_date(a)} to {fmt_date(b)}"
    if b:
        return f"closed {fmt_date(b)}"
    return ""


def plural(n, one, many=None):
    many = many or one + "s"
    return f"{n} {one if n == 1 else many}"


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def region_bounds(lines, name):
    """Return (start_idx, end_idx, indent) for the marker pair of `name`, or None."""
    start_re = re.compile(r"^(?P<indent>\s*)<!--\s*letters:" + re.escape(name) + r" START\b")
    end_re = re.compile(r"^\s*<!--\s*letters:" + re.escape(name) + r" END\b")
    start = end = indent = None
    for i, line in enumerate(lines):
        if start is None:
            m = start_re.match(line)
            if m:
                start, indent = i, m.group("indent")
        elif end_re.match(line):
            end = i
            break
    if start is None or end is None:
        return None
    return start, end, indent


def stamp(text, name, body, problems, rel):
    """Replace the inner lines of region `name` with `body` (list of unindented lines)."""
    lines = text.split("\n")
    bounds = region_bounds(lines, name)
    if bounds is None:
        problems.append(f"{rel}: missing region letters:{name} (paste the marker pair, then --write)")
        return text
    start, end, indent = bounds
    new = [indent + START_TMPL.format(name=name)]
    new += [(indent + ln) if ln else "" for ln in body]
    new.append(indent + END_TMPL.format(name=name))
    return "\n".join(lines[:start] + new + lines[end + 1:])


def strip_regions(text):
    return re.sub(r"<!--\s*letters:\w[\w-]* START\b.*?<!--\s*letters:\w[\w-]* END\s*-->", "", text, flags=re.S)


# ----------------------------------------------------------------------------- model
class Model:
    def __init__(self, root):
        self.root = root
        with open(os.path.join(root, REGISTRY_REL), encoding="utf-8") as fh:
            self.reg = json.load(fh)
        self.letters = self.reg["letters"]
        self.by_slug = {l["slug"]: l for l in self.letters}
        self.procs = self.reg["proceedings"]
        self.cycles = self.reg["cycles"]
        self.frameworks = self.reg["frameworks"]
        self.framework_papers = self.reg.get("framework_papers") or {}
        self.verified_on = self.reg["_meta"]["verified_on"]
        self.tracker = (self.reg.get("trackers") or {}).get("genius-act")
        self.federal = [l for l in self.letters if l["series"] == "federal"]
        self.n_federal = len(self.federal)
        self.n_recs = sum(l["rec_count"] for l in self.federal)
        for l in self.letters:
            l["_proc"] = self.procs[l["proceeding"]]
            l["_outcome"] = l["_proc"]["outcome"]
            l["_children"] = [c for c in self.letters if (c.get("supplements") or {}).get("slug") == l["slug"]]
        self.derive_closed_periods()
        self.pages = {}
        for l in self.letters:
            path = os.path.join(root, "letters", l["slug"], "index.html")
            self.pages[l["slug"]] = read(path) if os.path.isfile(path) else None

    def derive_closed_periods(self):
        """Show a comment period closed once its close date is before the date its proceeding was last checked.

        The registry marks a proceeding "open" by hand, and nothing moved it when its comment period closed: on
        2026-12-13 the hub's "Comment period open" filter read 27 while 14 of those periods had closed, the GENIUS Act
        tracker read "6 open for comment" with all six deadlines past, and the Board's R-1899 and R-1900 pages read
        "Comment period open" two weeks after their November 30 close. A close date is a calendar fact, so the
        renderer computes it. It reads the as-of date (the proceeding's own verified_on when later than the
        registry's), never the clock, so --check gives the same answer in CI on any day; moving verified_on after a
        re-check is what moves the statuses. Only "open" is derived: a final action or a withdrawal is a fact the
        registry records by hand, from its source.
        """
        for key, p in self.procs.items():
            closes = [l["comment_period"].get("close") for l in self.letters
                      if l["proceeding"] == key and l["comment_period"].get("close")]
            # outcome.comment_close: the deadline of a later notice on the same matter, which no letter's own period shows
            self._close_if_past(p["outcome"], p["outcome"].get("comment_close") or (max(closes) if closes else None), p.get("kind", ""))
        for a in (self.tracker or {}).get("actions", []):
            self._close_if_past(a["outcome"], a.get("comment_close"), a.get("kind", ""))

    def _close_if_past(self, o, close, kind):
        if o.get("state") != "open" or not close:
            return
        asof = max(self.verified_on, o.get("verified_on") or self.verified_on)
        if not_past(close, asof):
            return
        o["state"], o["status_label"] = derived_closed(kind)

    # ordering
    def newest_first(self):
        return sorted(self.letters, key=lambda l: (l["filed"], l["number"] or 0), reverse=True)

    def filing_order(self):
        return sorted(self.letters, key=lambda l: (l["filed"], l["number"] or 0))

    # labels
    def status_label(self, l):
        return l["_outcome"].get("status_label") or STATE_LABEL[l["_outcome"]["state"]]

    def status_class(self, l):
        return STATE_CLASS.get(l["_outcome"]["state"], "pending")

    def number_label(self, l):
        if l.get("number"):
            return f"No. {l['number']}"
        return "Open letter" if l.get("series") == "open" else "International response"

    def rec_phrase(self, l):
        if l["series"] == "international":
            return "international response"
        if l["series"] == "open":
            return "open letter"
        if l.get("supplements") and l["rec_count"] == 0:
            parent = self.by_slug[l["supplements"]["slug"]]
            return f"supplements No. {parent['number']}"
        return plural(l["rec_count"], "recommendation")

    def final_text(self, proceeding_key):
        """What the final action on a proceeding is called: a plan or a report is not a rule."""
        kind = self.procs[proceeding_key].get("kind", "").lower()
        if "plan" in kind:
            return "the published plan"
        if "consultation" in kind:
            return "the final report"
        if "paperwork reduction act" in kind:
            return "OMB's approval"
        if "rule change" in kind:
            return "the approved rule change"
        return "the final rule"

    def rec_status(self, l, r):
        """A recommendation still marked pending on a proceeding with final action is unassessed: "pending" means no final action yet.
        One that carries a note stays pending: somebody has read the final action, and the note says what the request still waits for."""
        if r["status"] == "pending" and l["_outcome"]["state"] == "final" and not r.get("status_note"):
            return "not-assessed"
        return r["status"]

    def current_watch(self):
        """Dates not yet past at the registry's as-of date, so a passed deadline cannot stay listed as next."""
        return sorted((w for w in self.reg.get("watch", []) if not_past(w["date"], self.verified_on)), key=lambda w: w["date"])

    def rec_disposition(self, l):
        """Short text for how a letter's recommendations stand."""
        if l["rec_count"] == 0:
            return None
        counts = {}
        for r in l["recommendations"]:
            status = self.rec_status(l, r)
            counts[status] = counts.get(status, 0) + 1
        if list(counts) == ["not-assessed"]:
            return f"{plural(l['rec_count'], 'recommendation')} filed; not yet assessed against {self.final_text(l['proceeding'])}"
        if list(counts) == ["pending"]:
            waits = l["_outcome"]["state"] in ("open", "closed-pending")
            return f"{plural(l['rec_count'], 'recommendation')} filed; {'no final action yet' if waits else 'none decided yet'}"
        parts = [f"{n} {REC_STATUS_LABEL[s].lower()}" for s, n in counts.items() if s != "pending"]
        if counts.get("pending"):
            parts.append(f"{counts['pending']} pending")
        return f"{plural(l['rec_count'], 'recommendation')} filed: " + ", ".join(parts)

    def referenced_by(self, l):
        """Later letters whose own text (outside generated regions) links or cites this one."""
        needles = [f"/letters/{l['slug']}/"]
        if l["docket"].get("comment_id"):
            needles.append(l["docket"]["comment_id"])
        out = []
        for other in self.filing_order():
            if other["slug"] == l["slug"] or other["filed"] < l["filed"]:
                continue
            page = self.pages.get(other["slug"])
            if not page:
                continue
            body = strip_regions(page)
            body = re.sub(r"<header>.*?</nav>\s*", "", body, flags=re.S)
            body = re.sub(r"<footer.*?</footer>", "", body, flags=re.S)
            body = re.sub(r"<section class=\"companions\".*?</section>", "", body, flags=re.S)
            if any(n in body for n in needles):
                out.append(other)
        return out


def date_verb(l):
    """What a letter's registry date records. The "open" series holds open letters: published on the program site
    and sent to the agency as a courtesy copy, never filed in a docket. Its "filed" field is the date on the
    letter's own date line, and every surface that prints it says "Dated", so an open letter is never shown as a
    filing, and the date stays true however long the signed push that publishes it waits. Open letters are outside
    every federal count (Model.federal here, OPEN_LETTER_SLUGS in check_letter_count.py), as the international
    responses are."""
    return "Dated" if l.get("series") == "open" else "Filed"


# ----------------------------------------------------------------------------- hub
def gen_summary(m):
    first = min(l["filed"] for l in m.federal)
    last = max(l["filed"] for l in m.federal)
    intl = [l for l in m.letters if l["series"] == "international"]
    opn = [l for l in m.letters if l["series"] == "open"]
    bits = [fmt_range(first, last), f"{m.n_recs} recommendations", f"{word(len(m.frameworks))} frameworks"]
    extra = []
    if intl:
        extra.append(f"{word(len(intl))} international {'response' if len(intl) == 1 else 'responses'}")
    if opn:
        extra.append(f"{word(len(opn))} open {'letter' if len(opn) == 1 else 'letters'}")
    if extra:
        bits.append("plus " + " and ".join(extra))
    return [f'<p class="letters-meta-strip">{" &middot; ".join(esc(b) for b in bits)}</p>']


def chip(axis, value, label, n=None, active=False):
    count = f' <span class="filter-n">{n}</span>' if n is not None else ""
    return (f'<button type="button" class="filter-btn{" active" if active else ""}" data-axis="{attr(axis)}" '
            f'data-value="{attr(value)}" aria-pressed="{"true" if active else "false"}">{esc(label)}{count}</button>')


def gen_toolbar(m):
    out = ['<div class="letters-toolbar" hidden>',
           '  <div class="letters-filters" role="group" aria-label="Filter letters">']
    # agency
    counts = {}
    for l in m.letters:
        counts[l["agency"]] = counts.get(l["agency"], 0) + 1
    out.append('    <div class="filter-group" data-axis="agency"><span class="filter-label">Agency:</span>')
    out.append("      " + chip("agency", "all", "All", active=True))
    for a in AGENCY_ORDER:
        if a in counts:
            out.append("      " + chip("agency", a, a, counts[a]))
    out.append("    </div>")
    # cycle
    counts = {}
    for l in m.letters:
        counts[l["cycle"]] = counts.get(l["cycle"], 0) + 1
    out.append('    <div class="filter-group" data-axis="cycle"><span class="filter-label">Cycle:</span>')
    out.append("      " + chip("cycle", "all", "All", active=True))
    for key, c in sorted(m.cycles.items(), key=lambda kv: kv[1]["order"]):
        if key in counts:
            out.append("      " + chip("cycle", key, c["label"], counts[key]))
    out.append("    </div>")
    # framework
    counts = {}
    for l in m.letters:
        for f in l["frameworks"]:
            counts[f] = counts.get(f, 0) + 1
    out.append('    <div class="filter-group" data-axis="framework"><span class="filter-label">Framework:</span>')
    out.append("      " + chip("framework", "all", "All", active=True))
    for key, label in m.frameworks.items():
        if key in counts:
            out.append("      " + chip("framework", key, label, counts[key]))
    out.append("    </div>")
    # status (only when the series is not all in one state)
    counts = {}
    for l in m.letters:
        counts[m.status_class(l)] = counts.get(m.status_class(l), 0) + 1
    if len(counts) > 1:
        out.append('    <div class="filter-group" data-axis="status"><span class="filter-label">Status:</span>')
        out.append("      " + chip("status", "all", "All", active=True))
        for key in ["open", "pending", "final", "closed", "withdrawn"]:
            if key in counts:
                label = {"open": "Comment period open", "pending": "Final action pending", "final": "Final action issued",
                         "closed": "Closed, no decision due", "withdrawn": "Withdrawn"}[key]
                out.append("      " + chip("status", key, label, counts[key]))
        out.append("    </div>")
    out.append("  </div>")
    out += ['  <div class="letters-controls">',
            '    <div class="filter-group" role="group" aria-label="Order"><span class="filter-label">Order:</span>',
            '      <button type="button" class="filter-btn active" data-sort="newest" aria-pressed="true">Newest first</button>',
            '      <button type="button" class="filter-btn" data-sort="filing" aria-pressed="false">Filing order</button>',
            "    </div>",
            '    <div class="filter-group" role="group" aria-label="View"><span class="filter-label">View:</span>',
            '      <button type="button" class="filter-btn active" data-view="cards" aria-pressed="true">Cards</button>',
            '      <button type="button" class="filter-btn" data-view="list" aria-pressed="false">List</button>',
            "    </div>",
            "  </div>",
            '  <p class="filter-count-wrap" hidden><span class="filter-count" aria-live="polite"></span>'
            ' <button type="button" class="filter-reset">Clear filters</button></p>',
            "</div>"]
    return out


def card_attrs(m, l):
    return (f'data-slug="{attr(l["slug"])}" data-agency="{attr(l["agency"])}" data-cycle="{attr(l["cycle"])}" '
            f'data-frameworks="{attr(" ".join(l["frameworks"]))}" data-status="{attr(m.status_class(l))}" '
            f'data-filed="{attr(l["filed"])}" data-number="{l["number"] or 0}" data-series="{attr(l["series"])}" '
            f'data-identifiers="{attr(" | ".join(letter_identifiers(l)))}"')


def gen_card(m, l):
    gaps = l["gaps"]
    if l.get("gaps_label") and gaps.startswith(l["gaps_label"]):
        gaps = gaps[len(l["gaps_label"]):].strip()
    # Status lives in the outcomes ledger, not on every card.
    meta = [b for b in (l["filed"], l["agency_display"], l["frameworks_display"], m.rec_phrase(l)) if b]
    lines = [f'<a href="/letters/{attr(l["slug"])}/" class="companion-card letter-card" {card_attrs(m, l)}>',
             f'  <span class="card-number">{esc(m.number_label(l))}</span>',
             f'  <strong>{esc(l["title"])}</strong>',
             f'  <span class="card-thesis">{esc(l["thesis"])}</span>']
    if gaps:
        label = f'<em>{esc(l["gaps_label"])}</em> ' if l.get("gaps_label") else ""
        lines.append(f'  <span class="card-gaps">{label}{esc(gaps)}</span>')
    lines.append(f'  <span class="card-meta">{" &middot; ".join(esc(b) for b in meta)}</span>')
    lines.append("</a>")
    return lines


def gen_row(m, l):
    docket = l["docket"]
    plain = l["_proc"]["plain_name"]
    plain = plain[:1].upper() + plain[1:]
    hover = title_attr("; ".join(unique([docket["label"], proceeding_hover(l["_proc"])])))
    dock = (f'<a href="{attr(docket["url"])}" target="_blank" rel="noopener noreferrer"{hover}>{esc(plain)}</a>'
            if docket.get("url") else esc(plain))
    recs = str(l["rec_count"]) if l["rec_count"] else ("supp." if l.get("supplements") else "")
    # The column is "Filed"; an open letter was never filed, and its cell says what its date is.
    published = (' <span class="letters-outcome-id">open letter, dated</span>' if date_verb(l) == "Dated" else "")
    return [f"<tr {card_attrs(m, l)}>",
            f'  <td data-label="Filed"><time datetime="{attr(l["filed"])}">{esc(l["filed"])}</time>{published}</td>',
            f'  <td data-label="Letter"><span class="list-number">{esc(m.number_label(l))}</span> '
            f'<a href="/letters/{attr(l["slug"])}/">{esc(l["short_title"])}</a></td>',
            f'  <td data-label="Agency">{esc(l["agency_display"])}</td>',
            f'  <td data-label="Proceeding">{dock}</td>',
            f'  <td data-label="Recs">{esc(recs)}</td>',
            f'  <td data-label="Status"><span class="status-chip status-chip--{attr(m.status_class(l))}">{esc(m.status_label(l))}</span></td>',
            (f'  <td data-label="PDF"><a href="{attr(l["pdf"])}" target="_blank" rel="noopener noreferrer">PDF</a></td>'
             if l.get("pdf") else  # filed as comment-box text with no attachment: its text is on its page
             f'  <td data-label="PDF"><a href="/letters/{attr(l["slug"])}/">Text</a></td>'),
            "</tr>"]


def gen_index(m):
    out = ['<div class="letters-index view-cards" id="letters-index">',
           '  <div class="companion-cards letters-cards">']
    for l in m.newest_first():
        out += ["    " + ln for ln in gen_card(m, l)]
    out += ["  </div>",
            '  <div class="letters-list-wrap letters-timeline-table" role="region" aria-label="Letters as a list">',
            '    <table class="letters-timeline letters-list letters-stackable">',
            "      <thead>",
            "        <tr><th>Filed</th><th>Letter</th><th>Agency</th><th>Proceeding</th><th>Recs</th><th>Status</th><th>PDF</th></tr>",
            "      </thead>",
            "      <tbody>"]
    for l in m.newest_first():
        out += ["        " + ln for ln in gen_row(m, l)]
    out += ["      </tbody>", "    </table>", "  </div>", "</div>"]
    combined = os.path.join(m.root, "letters", "all-letters.pdf")
    pdf_note = ""
    if os.path.isfile(combined):
        mb = os.path.getsize(combined) / 1e6
        text_only = [l["number"] for l in m.federal if not l.get("pdf")]  # typed into a comment box, so the PDF lists them without pages
        n = m.n_federal - len(text_only)
        some = f'{n} of the {m.n_federal}' if text_only else f'All {word(n)}'
        rest = ' Typed into a comment box, and so without pages there: ' + ', '.join(f'No. {x}' for x in text_only) + '.' if text_only else ''
        pdf_note = (f' {some} are also compiled, with a contents page and bookmarks, in '
                    f'<a href="/letters/all-letters.pdf">one PDF for reviewers</a> ({mb:.1f} MB).{rest}')
    note = ('Every recommendation is listed in the <a href="/letters/recommendations/">recommendation index</a>.'
            + pdf_note)
    out.append(f'<p class="letters-note">{note}</p>')
    return out


_STATUS_BOILER = (
    "No final rule located as of the verification date.",
    "No final strategic plan located as of the verification date.",
    "No final report located as of the verification date.",
)


def not_past(date, asof):
    """ISO dates of day or month precision: true while the date is not before the as-of date at the same precision."""
    return date >= asof[:len(date)]


def derived_closed(kind):
    """(state, status label) for a comment period Model.derive_closed_periods closed.

    A rule change in effect on filing, a change already approved and a meeting have no decision to wait for. Until
    2026-12-30 they carried the state of a proposal that waits for its final rule, so the hub's filter "Final action
    pending" listed them. Everything else gets the registry's closed-pending state.
    """
    k = (kind or "").lower()
    if "meeting" in k:
        return "closed", "Statements closed"
    if "effective on filing" in k:
        return "closed", "In effect; comments closed"
    if "approved" in k:
        return "closed", "Approved; comments closed"
    return "closed-pending", "Comment period closed; final action pending"


def final_action_text(fa):
    """The final action in words, linked, with its citation in the hover title; then its date."""
    label = fa.get("label") or "Final text"
    linked = (f'<a href="{attr(fa["url"])}" target="_blank" rel="noopener noreferrer"{title_attr(fa.get("ref"))}>{esc(label)}</a>'
              if fa.get("url") else f'<span{title_attr(fa.get("ref"))}>{esc(label)}</span>')
    return linked + (f" ({esc(fmt_date(fa['date']))})" if fa.get("date") else "")


def effective_text(o):
    """The day a rule takes effect, in words, from outcome.effective; outcome.effective_label says which part when it is not all."""
    return f"{o.get('effective_label') or 'effective'} {fmt_date(o['effective'])}" if o.get("effective") else ""


def visible_note(note):
    """Drop a note that only restates the status chip. Keep any fact it adds."""
    text = note or ""
    for sentence in _STATUS_BOILER:
        text = text.replace(sentence, " ")
    return " ".join(text.split())


def gen_outcomes(m):
    tracker_link = (' The GENIUS Act rulemakings, including those the program did not comment on, are followed on the '
                    '<a href="/trackers/genius-act/">GENIUS Act rulemaking tracker</a>.' if m.tracker else '')
    seen = []
    for l in m.filing_order():
        if l["proceeding"] not in seen:
            seen.append(l["proceeding"])
    counts = {}
    for key in seen:
        o = m.procs[key]["outcome"]
        label = o.get("status_label") or STATE_LABEL[o["state"]]
        counts[label] = counts.get(label, 0) + 1
    def soften(label):
        first = label.split(" ", 1)[0]
        if first.isupper() and len(first) > 1:
            return label
        return label[:1].lower() + label[1:]
    bits = [f"{n} {soften(label)}" for label, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    intl = sorted({l["agency_display"] for l in m.letters if l.get("series") == "international" and l["proceeding"] in seen})
    incl = f" ({', '.join(intl)} included)" if intl else ""
    rollup = (f"Status of the {len(seen)} proceedings below, one per rulemaking or consultation{incl}: "
              + " &middot; ".join(bits) + ".")
    out = [f'<p class="letters-outcomes-lede">{rollup}</p>',
           '<details class="letters-fold">',
           '  <summary>Proceedings, sources, and next dates</summary>',
           f'<p class="letters-outcomes-lede">One row per rulemaking or consultation, in filing order. A joint rulemaking filed at several agency dockets is one row.{tracker_link}</p>',
           '<div class="letters-timeline-table" role="region" aria-label="Outcomes by proceeding">',
           '  <table class="letters-timeline letters-outcomes letters-stackable">',
           "    <thead>",
           "      <tr><th>Proceeding</th><th>Letters</th><th>Comments closed</th><th>Status</th><th>Recommen&shy;dations</th></tr>",
           "    </thead>",
           "    <tbody>"]
    for key in seen:
        p = m.procs[key]
        ls = [l for l in m.filing_order() if l["proceeding"] == key]
        o = p["outcome"]
        letters = ", ".join(f'<a href="/letters/{attr(l["slug"])}/">{esc(m.number_label(l) if l.get("number") or l.get("series") == "open" else l["agency"])}</a>' for l in ls)
        closes = sorted({l["comment_period"].get("close") for l in ls if l["comment_period"].get("close")})
        closed = ", ".join(fmt_date(c) for c in closes) or "n/a"
        if o.get("comment_close"):
            closed += f"; second notice: {fmt_date(o['comment_close'])}"
        n_recs = sum(l["rec_count"] for l in ls)
        counts = {}
        for l in ls:
            for r in l["recommendations"]:
                rs = m.rec_status(l, r)
                counts[rs] = counts.get(rs, 0) + 1
        if n_recs == 0:
            recs = "n/a"
        elif list(counts) == ["not-assessed"]:
            recs = f"{n_recs} filed; not yet assessed against {m.final_text(key)}"
        elif list(counts) == ["pending"]:
            recs = f"{n_recs} filed; none decided yet"
        else:
            recs = f"{n_recs} filed: " + ", ".join(f"{n} {REC_STATUS_LABEL[s].lower()}" for s, n in counts.items())
        hover = title_attr(proceeding_hover(p))
        name = (f'<a href="{attr(p["url"])}" target="_blank" rel="noopener noreferrer"{hover}>{esc(p["name"])}</a>' if p.get("url") else f'<span{hover}>{esc(p["name"])}</span>')
        ident = esc("Final rule" if o["state"] == "final" and p["kind"] == "Proposed rule" else p["kind"])
        status = f'<span class="status-chip status-chip--{attr(STATE_CLASS.get(o["state"], "pending"))}">{esc(o.get("status_label") or STATE_LABEL[o["state"]])}</span>'
        if o.get("final_action"):
            status += f'<br><span class="letters-outcome-id">{final_action_text(o["final_action"])}</span>'
        if o.get("effective"):
            status += f'<br><span class="letters-outcome-id">{esc(effective_text(o))}</span>'
        out += ["      <tr>",
                f'        <td data-label="Proceeding">{name}<br><span class="letters-outcome-id">{ident}</span></td>',
                f'        <td data-label="Letters">{letters}</td>',
                f'        <td data-label="Comments closed">{esc(closed)}</td>',
                f'        <td data-label="Status">{status}</td>',
                f'        <td data-label="Recommendations">{esc(recs)}</td>',
                "      </tr>"]
        note = visible_note(o.get("note"))
        if note:
            srcs = " ".join(source_link(s) for s in o.get("sources", []))
            out.append(f'      <tr class="letters-outcome-note"><td colspan="5">{esc(note)}{(" " + srcs) if srcs else ""}</td></tr>')
    out += ["    </tbody>", "  </table>", "</div>"]
    watch = m.current_watch()
    if watch:
        out.append('<h3 id="next-dates">Next dates</h3>')
        out.append('<ul class="letters-watch">')
        for w in watch:
            srcs = " ".join(source_link(s, "source") for s in w.get("sources", []))
            out.append(f'  <li><time datetime="{attr(w["date"])}">{esc(fmt_date(w["date"]))}</time>: {esc(w["text"])}{(" (" + srcs + ")") if srcs else ""}</li>')
        out.append("</ul>")
    out.append("</details>")
    out.append(f'<p class="letters-asof">Last checked {esc(fmt_date(m.verified_on))}. A final rule, an adopted recommendation or a citation by another filer is recorded here and on the letter page when it is verified.</p>')
    return out


def gen_collection_jsonld(m):
    first = min(l["filed"] for l in m.federal)
    last = max(l["filed"] for l in m.federal)
    agencies = sorted({a for l in m.federal for a in l["agencies"]})
    items = []
    for i, l in enumerate([x for x in m.filing_order() if x["series"] == "federal"], 1):
        items.append('      { "@type": "ListItem", "position": %d, "name": %s, "item": "%s/letters/%s/" }'
                     % (i, json.dumps(l["headline"]), SITE, l["slug"]))
    desc = (f"The Tokenization Systems Federal Comment Letter Program: {word(m.n_federal)} letters across "
            f"{word(len(agencies))} agencies, filed {fmt_range(first, last)}. "
            f"{m.n_recs} recommendations applying CLII, MVEP, and the control-layer framework, with the "
            f"outcome of each proceeding tracked as it issues.")
    return ['<script type="application/ld+json">',
            "{",
            '  "@context": "https://schema.org",',
            '  "@type": "CollectionPage",',
            '  "name": "Federal Comment Letters",',
            f'  "description": {json.dumps(desc)},',
            '  "accessibilityFeature": ["alternativeText", "readingOrder", "structuralNavigation", "highContrastDisplay"],',
            f'  "url": "{SITE}/letters/",',
            f'  "mainEntityOfPage": {{ "@type": "WebPage", "@id": "{SITE}/letters/" }},',
            f'  "publisher": {{ "@type": "Organization", "name": "Tokenization Systems", "url": "{SITE}" }},',
            '  "mainEntity": {',
            '    "@type": "ItemList",',
            f'    "name": {json.dumps("Federal Comment Letter Program (" + word(m.n_federal) + " letters, " + fmt_range(first, last) + ")")},',
            f'    "numberOfItems": {m.n_federal},',
            '    "itemListElement": [',
            ",\n".join(items),
            "    ]",
            "  }",
            "}",
            "</script>"]


# ----------------------------------------------------------------------------- letter pages
def gen_status_badge(m, l):
    return [f'<span class="badge badge-status-{attr(m.status_class(l))}">{esc(m.status_label(l))}</span>']


def gen_outcome(m, l):
    """Condensed status for the hand-authored "Docket and status" block.

    The comment period stays in the page's metadata strip, and the status chip is
    the status-badge region. A note longer than a short update folds.
    """
    o = l["_outcome"]
    # A proceeding re-checked after the registry-wide date states its own, later date (its outcome.verified_on).
    # Otherwise a letter filed after the last registry-wide check reads "as of" a day before it was filed
    # (S7-2026-30, filed 2026-11-03, read "as of October 23, 2026"). Every older proceeding keeps the registry date.
    asof = max(m.verified_on, o.get("verified_on") or m.verified_on)
    bits = [f"as of {esc(fmt_date(asof))}"]
    disp = m.rec_disposition(l)
    if disp:
        bits.append(esc(disp))
    if o.get("final_action"):
        bits.append(final_action_text(o["final_action"]))
    if o.get("effective"):
        bits.append(esc(effective_text(o)))
    out = [f'<p class="letter-status-line">{" &middot; ".join(bits)}</p>']
    links = []
    if l.get("supplements"):
        parent = m.by_slug[l["supplements"]["slug"]]
        recs = l["supplements"].get("recommendations")
        tail = f", Recommendation {', '.join(str(r) for r in recs)}" if recs else ""
        links.append(f'Supplements <a href="/letters/{attr(parent["slug"])}/">No. {parent["number"]}: {esc(parent["short_title"])}</a>{esc(tail)}')
    if l["_children"]:
        kids = ", ".join(f'<a href="/letters/{attr(c["slug"])}/">No. {c["number"]}: {esc(c["short_title"])}</a>' for c in l["_children"])
        links.append(f"Supplemented by {kids}")
    refs = [r for r in m.referenced_by(l) if r["slug"] not in {c["slug"] for c in l["_children"]}]
    if refs:
        ref_links = ", ".join(f'<a href="/letters/{attr(r["slug"])}/">{esc(m.number_label(r))}</a>' for r in refs)
        links.append(f"Referenced by other letters: {ref_links}")
    if l.get("cited_by"):
        cites = "; ".join((f'<a href="{attr(c["url"])}" target="_blank" rel="noopener noreferrer">{esc(c["who"])}</a>' if c.get("url") else esc(c["who"])) + (f", {esc(c['what'])}" if c.get("what") else "") for c in l["cited_by"])
        links.append(f"Cited by {cites}")
    if links:
        out.append(f'<p class="letter-status-links">{". ".join(links)}.</p>')
    decided = [r for r in l["recommendations"] if r["status"] != "pending" or r.get("status_note")]
    if decided:
        out.append('<ul class="letter-outcome-recs">')
        for r in decided:
            note = f": {esc(r['status_note'])}" if r.get("status_note") else ""
            out.append(f'  <li><a href="#rec-{r["n"]}">Recommendation {r["n"]}</a> <span class="rec-status rec-status--{attr(r["status"])}">{esc(REC_STATUS_LABEL[r["status"]])}</span>{note}</li>')
        out.append("</ul>")
    note = visible_note(o.get("note"))
    if note:
        srcs = "; ".join(source_link(s) for s in o.get("sources", []))
        body = f'{esc(note)}{(" Source: " + srcs + ".") if srcs else ""}'
        if len(note) > 400:
            out += ['<details class="letter-status-more">',
                    "  <summary>Status note</summary>",
                    f'  <p class="letter-outcome-note">{body}</p>',
                    "</details>"]
        else:
            out.append(f'<p class="letter-outcome-note">{body}</p>')
    return out + gen_corrections(l)


def gen_corrections(l):
    """What we have found wrong in a letter since it was filed, folded under one line that says how many statements it is.

    A filed letter is never changed, so its page says what is right. Each record of the letter's `corrections` in the
    registry holds `date` (the day of the correction), `text` (what the letter says and what is right, in plain words,
    without an identifier) and `sources` (title, url, ref), the first original that settles it. validate_corrections()
    refuses a record without them.
    """
    fixes = l.get("corrections") or []
    if not fixes:
        return []
    out = ['<details class="letter-status-more letter-corrections">',
           f"  <summary>Corrections to this letter ({len(fixes)})</summary>",
           '  <p class="letter-outcome-note">The letter stands here as it was filed. These statements in it are wrong or too strong.</p>',
           '  <ul class="letter-outcome-recs">']
    for c in fixes:
        srcs = "; ".join(source_link(s) for s in c["sources"])
        out.append(f'    <li>{esc(c["text"])} Source: {srcs}. <span class="letters-outcome-id">Corrected {esc(fmt_date(c["date"]))}.</span></li>')
    return out + ["  </ul>", "</details>"]


def validate_corrections(letters):
    """One line for each correction record that a reader could not check: no day, no text, no source with an address, or a dash."""
    bad = []
    for l in letters:
        for i, c in enumerate(l.get("corrections") or [], 1):
            where = f"registry: {l['slug']} correction {i}"
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", c.get("date") or ""):
                bad.append(f"{where}: date is not YYYY-MM-DD")
            if not (c.get("text") or "").strip().endswith("."):
                bad.append(f"{where}: text is missing or does not end with a period")
            if not c.get("sources") or not all(s.get("title") and s.get("url") for s in c["sources"]):
                bad.append(f"{where}: no source with a title and an address")
            if re.search("[\u2013\u2014]", c.get("text") or ""):
                bad.append(f"{where}: text holds a dash")
    return bad


def gen_official_references(m, l):
    """The letter's numbers, collapsed: the one place on a letter page where they are visible text."""
    p, d, o = l["_proc"], l["docket"], l["_outcome"]

    def link(url, text):
        return f'<a href="{attr(url)}" target="_blank" rel="noopener noreferrer">{esc(text)}</a>' if url else esc(text)

    items = []
    for part in unique(x.strip() for x in (p.get("identifier") or "").split(";")):
        items.append(link(d.get("url") or p.get("url"), part) if part.startswith(("Docket", "File")) else esc(part))
    cite = p.get("fr") or d.get("fr_citation")
    if cite:
        doc = f" (FR Doc {p['fr_doc']})" if p.get("fr_doc") else ""
        items.append("Federal Register: " + link(f"https://www.federalregister.gov/d/{p['fr_doc']}" if p.get("fr_doc") else None, cite + doc))
    if p.get("cfr"):
        items.append("Code of Federal Regulations: " + esc(p["cfr"]))
    items += [esc(x) for x in p.get("also_identifiers") or []]
    fa = o.get("final_action") or {}
    if fa.get("ref"):  # an approval of forms or of a rule change is not a final rule: name the action as its label does
        what = fa.get("label") or "Final rule text"
        items.append(("Final rule" if what == "Final rule text" else esc(what)) + ": " + link(fa.get("url"), fa["ref"]))
    if d.get("comment_id"):
        items.append("Posted comment: " + link(d.get("comment_url"), d["comment_id"]))
    elif d.get("tracking_number"):
        items.append("Regulations.gov tracking number: " + esc(d["tracking_number"]))
    parent = m.by_slug[l["supplements"]["slug"]] if l.get("supplements") else None
    if parent and parent["docket"].get("comment_id"):
        items.append("Supplements posted comment: " + link(parent["docket"].get("comment_url"), parent["docket"]["comment_id"]))
    out = ['<details class="letter-status-more letter-official-refs">', "  <summary>Official references</summary>", "  <ul>"]
    out += [f"    <li>{item}</li>" for item in items]
    out += ["  </ul>", "</details>"]
    return out


def related_card(href, kicker, title, sub):
    return [f'<a href="{attr(href)}" class="companion-card">',
            f'  <strong>{esc(kicker)}: {esc(title)} &rarr;</strong>',
            f"  <span>{esc(sub)}</span>",
            "</a>"]


def gen_related(m, l):
    cards, used = [], {l["slug"]}

    def add(other, kicker):
        if other["slug"] in used:
            return
        used.add(other["slug"])
        sub = f"{fmt_date(other['filed'])} · {other['agency_display']} · {m.status_label(other)}".replace("·", "&middot;")
        cards.extend([f'<a href="/letters/{attr(other["slug"])}/" class="companion-card">',
                      f'  <strong>{esc(kicker)}: {esc(other["short_title"])} &rarr;</strong>',
                      f'  <span>{esc(fmt_date(other["filed"]))} &middot; {esc(other["agency_display"])} &middot; {esc(m.status_label(other))}</span>',
                      "</a>"])

    if l.get("supplements"):
        add(m.by_slug[l["supplements"]["slug"]], "Supplements")
    for c in l["_children"]:
        add(c, "Supplemented by")
    for other in m.filing_order():
        if other["proceeding"] == l["proceeding"]:
            add(other, "Same proceeding")
    same_cycle = [o for o in m.letters if o["cycle"] == l["cycle"] and o["slug"] not in used]
    same_cycle.sort(key=lambda o: abs((int(o["filed"].replace("-", "")) - int(l["filed"].replace("-", "")))))
    for other in same_cycle[:2]:
        add(other, "Same cycle")
    # every paper the registry lists, not only the first: a letter that applies CLII and MVEP
    # links both defining papers, and says which framework each one defines
    for p in l.get("papers") or []:
        defines = [f for f in l["frameworks"] if m.framework_papers.get(f) == p["url"]]
        # a paper row's own note wins: a letter can name a framework without applying it (the OCC open letter)
        sub = p.get("note") or (
            f"Defines the {m.frameworks[defines[0]]} framework this letter applies." if defines
            else "The research behind this letter.")
        cards += related_card(p["url"], p["kind"].capitalize(), p["label"], sub)
    if not cards:
        return []
    out = ['<section class="companions" aria-labelledby="companions-heading">',
           '  <h3 id="companions-heading">Related</h3>',
           '  <div class="companion-cards">']
    out += ["    " + ln for ln in cards]
    out += ["  </div>", "</section>"]
    return out


CHIP_RE = re.compile(r'\s*<span class="rec-status rec-status--[\w-]+">[^<]*</span>')


def sync_rec_chips(page, l):
    """Ensure each <li id="rec-N"> carries a status chip exactly when its status is not pending."""
    for r in l["recommendations"]:
        pat = re.compile(r'(<li id="' + re.escape(r["id"]) + r'">)(.*?)(</li>)', re.S)
        mm = pat.search(page)
        if not mm:
            continue
        inner = CHIP_RE.sub("", mm.group(2), count=1)
        if r["status"] != "pending":
            inner = inner + f' <span class="rec-status rec-status--{attr(r["status"])}">{esc(REC_STATUS_LABEL[r["status"]])}</span>'
        page = page[:mm.start()] + mm.group(1) + inner + mm.group(3) + page[mm.end():]
    return page


FILED_CHIP_RE = re.compile(r'(<div class="paper-badges[^"]*">\s*<span class="badge">)([^<]*)(</span>)')


def sync_filed_chip(page, l, rel, problems):
    """Write the date chip under the breadcrumb as "Filed <date>" from the registry, so it says what it dates.
    An open letter's chip reads "Dated <date>" (date_verb)."""
    mm = FILED_CHIP_RE.search(page)
    if not mm:
        problems.append(f"{rel}: no date chip under the breadcrumb (a paper-badges row whose first badge is the filed date)")
        return page
    want = f"{date_verb(l)} {fmt_date(l['filed'])}"
    if mm.group(2) == want:
        return page
    return page[:mm.start(2)] + want + page[mm.end(2):]


NOT_PROSE_RE = re.compile(r'(<!--\s*letters:\w[\w-]* START\b.*?<!--\s*letters:\w[\w-]* END\s*-->|<li id="rec-[\w-]+">.*?</li>)', re.S)
MONTHS = "January February March April May June July August September October November December".split()
DUE_RE = re.compile(r"\b(comments) are (due)((?: by)? (" + "|".join(MONTHS) + r") (\d{1,2})(?:, (\d{4}))?\b)?", re.I)
CLOSES_RE = re.compile(r"\b(before the comment period) closes\b")


def sync_comment_tense(page, close, asof):
    """Put a letter page's hand-written sentences about its comment period in the past once the period has closed.

    "Comments are due December 4, 2026." and "eight days before the comment period closes" kept their tense beside a badge
    that had moved: nine pages read so on 2026-12-22. The rule and the as-of date are the badge's, so the two always
    agree. A sentence that names a date is judged by that date (a date with no year takes the close date's year), and one
    that names none by the letter's own close date. The generated blocks are left alone, and so are the recommendations:
    they restate the filed letter, and the recommendation index prints the same words.
    """
    if not close:
        return page

    def due(mm):
        day = close
        if mm.group(3):
            day = f"{mm.group(6) or close[:4]}-{MONTHS.index(mm.group(4).capitalize()) + 1:02d}-{int(mm.group(5)):02d}"
        return mm.group(0) if not_past(day, asof) else f"{mm.group(1)} were {mm.group(2)}{mm.group(3) or ''}"

    parts = NOT_PROSE_RE.split(page)
    for i in range(0, len(parts), 2):
        parts[i] = DUE_RE.sub(due, parts[i])
        if not not_past(close, asof):
            parts[i] = CLOSES_RE.sub(r"\1 closed", parts[i])
    return "".join(parts)


# ----------------------------------------------------------------------------- recommendation index
def gen_recommendations(m):
    letters = [l for l in m.filing_order() if l["rec_count"]]
    topics, agencies, statuses = {}, {}, {}
    for l in letters:
        agencies[l["agency"]] = agencies.get(l["agency"], 0) + l["rec_count"]
        for r in l["recommendations"]:
            status = m.rec_status(l, r)
            statuses[status] = statuses.get(status, 0) + 1
            for t in r["topics"]:
                topics[t] = topics.get(t, 0) + 1
    out = ['<div class="letters-toolbar" hidden>',
           '  <div class="letters-filters" role="group" aria-label="Filter recommendations">',
           '    <div class="filter-group" data-axis="agency"><span class="filter-label">Agency:</span>',
           "      " + chip("agency", "all", "All", active=True)]
    for a in AGENCY_ORDER:
        if a in agencies:
            out.append("      " + chip("agency", a, a, agencies[a]))
    out += ["    </div>",
            '    <div class="filter-group" data-axis="topic"><span class="filter-label">Topic:</span>',
            "      " + chip("topic", "all", "All", active=True)]
    for t, n in sorted(topics.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append("      " + chip("topic", t, t, n))
    out.append("    </div>")
    if len(statuses) > 1:
        out.append('    <div class="filter-group" data-axis="status"><span class="filter-label">Status:</span>')
        out.append("      " + chip("status", "all", "All", active=True))
        for s in ["adopted", "partly-adopted", "noted", "not-adopted", "not-assessed", "pending"]:
            if s in statuses:
                out.append("      " + chip("status", s, REC_STATUS_LABEL[s], statuses[s]))
        out.append("    </div>")
    out += ["  </div>",
            '  <div class="letters-controls">',
            '    <div class="filter-group" role="group" aria-label="Order"><span class="filter-label">Order:</span>',
            '      <button type="button" class="filter-btn active" data-sort="filing" aria-pressed="true">Filing order</button>',
            '      <button type="button" class="filter-btn" data-sort="newest" aria-pressed="false">Newest first</button>',
            "    </div>",
            "  </div>",
            '  <p class="filter-count-wrap" hidden><span class="filter-count" aria-live="polite"></span>'
            ' <button type="button" class="filter-reset">Clear filters</button></p>',
            "</div>",
            '<div class="letters-timeline-table" role="region" aria-label="All recommendations">',
            '  <table class="letters-timeline rec-index letters-stackable" id="rec-index">',
            "    <thead>",
            "      <tr><th>No.</th><th>Letter</th><th>Recommen&shy;dation</th><th>Topics</th><th>Status</th></tr>",
            "    </thead>",
            "    <tbody>"]
    for l in letters:
        for r in l["recommendations"]:
            rid = f"r-{l['number']}-{r['n']}"
            topics_attr = " ".join(t.replace(" ", "-").replace("/", "-").lower() for t in r["topics"])
            out += [f'      <tr id="{rid}" data-agency="{attr(l["agency"])}" data-cycle="{attr(l["cycle"])}" data-topic="{attr(topics_attr)}" '
                    f'data-status="{attr(m.rec_status(l, r))}" data-filed="{attr(l["filed"])}" data-number="{l["number"]}" data-n="{r["n"]}" '
                    f'data-identifiers="{attr(" | ".join(unique([r.get("refs")] + letter_identifiers(l))))}">',
                    f'        <td data-label="No."><a href="#{rid}" class="rec-anchor">{l["number"]}.{r["n"]}</a></td>',
                    f'        <td data-label="Letter"><a href="/letters/{attr(l["slug"])}/">No. {l["number"]} {esc(l["short_title"])}</a><br>'
                    f'<span class="letters-outcome-id">{esc(l["agency_display"])} &middot; {esc(fmt_date(l["filed"]))}</span></td>',
                    f'        <td data-label="Recommendation"><a href="/letters/{attr(l["slug"])}/#{attr(r["id"])}">{esc(r["ask"])}</a>'
                    + (f'<br><span class="letters-outcome-id">Outcome: {esc(r["status_note"])}</span>' if r.get("status_note") else "") + "</td>",
                    f'        <td data-label="Topics">{esc(", ".join(r["topics"]))}</td>',
                    f'        <td data-label="Status"><span class="rec-status rec-status--{attr(m.rec_status(l, r))}">{esc(REC_STATUS_LABEL[m.rec_status(l, r)])}</span></td>',
                    "      </tr>"]
    out += ["    </tbody>", "  </table>", "</div>",
            f'<p class="letters-asof">{m.n_recs} recommendations across {len(letters)} letters. Status as of {esc(fmt_date(m.verified_on))}; topics are editorial tags for filtering, not the letters\' own headings.</p>']
    return out


def gen_recs_jsonld(m):
    letters = [l for l in m.filing_order() if l["rec_count"]]
    items = []
    for i, l in enumerate(letters, 1):
        items.append('      { "@type": "ListItem", "position": %d, "name": %s, "item": "%s/letters/%s/#rec-1" }'
                     % (i, json.dumps(f"No. {l['number']} {l['short_title']}: {plural(l['rec_count'], 'recommendation')}"), SITE, l["slug"]))
    return ['<script type="application/ld+json">',
            "{",
            '  "@context": "https://schema.org",',
            '  "@type": "CollectionPage",',
            '  "name": "Recommendation index",',
            f'  "description": {json.dumps(f"All {m.n_recs} recommendations from the Tokenization Systems Federal Comment Letter Program in one table, by letter, agency, topic and status.")},',
            f'  "url": "{SITE}/letters/recommendations/",',
            f'  "mainEntityOfPage": {{ "@type": "WebPage", "@id": "{SITE}/letters/recommendations/" }},',
            f'  "publisher": {{ "@type": "Organization", "name": "Tokenization Systems", "url": "{SITE}" }},',
            f'  "isPartOf": {{ "@type": "WebPage", "@id": "{SITE}/letters/" }},',
            '  "mainEntity": {',
            '    "@type": "ItemList",',
            f'    "name": {json.dumps(f"Recommendations by letter ({m.n_recs} in {len(letters)} letters)")},',
            f'    "numberOfItems": {len(letters)},',
            '    "itemListElement": [',
            ",\n".join(items),
            "    ]",
            "  }",
            "}",
            "</script>"]


# ----------------------------------------------------------------------------- feed
def xml(s):
    return html.escape("" if s is None else str(s), quote=True)


def gen_feed(m):
    letters = m.newest_first()
    updated = max(l["filed"] for l in letters) + "T00:00:00Z"
    out = ['<?xml version="1.0" encoding="utf-8"?>',
           '<feed xmlns="http://www.w3.org/2005/Atom">',
           "  <title>Tokenization Systems: comment letters</title>",
           f"  <subtitle>Federal comment letters{', open letters' if any(l['series'] == 'open' for l in letters) else ''} and international standard-setter responses, newest first. {m.n_recs} recommendations across {word(m.n_federal)} federal letters.</subtitle>",
           f'  <link href="{SITE}/letters/feed.xml" rel="self" type="application/atom+xml"/>',
           f'  <link href="{SITE}/letters/" rel="alternate" type="text/html"/>',
           f"  <id>{SITE}/letters/</id>",
           f"  <updated>{updated}</updated>",
           "  <author><name>Zach Zukowski</name><uri>" + SITE + "/</uri></author>",
           "  <rights>CC BY 4.0</rights>"]
    for l in letters:
        out += ["  <entry>",
                f"    <title>{xml(l['headline'])}</title>",
                f'    <link href="{SITE}/letters/{l["slug"]}/" rel="alternate" type="text/html"/>',
                *([f'    <link href="{SITE}{l["pdf"]}" rel="enclosure" type="application/pdf" title="{date_verb(l)} PDF"/>']
                  if l.get("pdf") else []),  # no enclosure for a letter filed as comment-box text
                f"    <id>{SITE}/letters/{l['slug']}/</id>",
                f"    <published>{l['filed']}T00:00:00Z</published>",
                f"    <updated>{l['filed']}T00:00:00Z</updated>",
                f'    <category term="{xml(l["agency"])}" label="{xml(l["agency_display"])}"/>',
                f'    <category term="{xml(l["cycle"])}" label="{xml(m.cycles[l["cycle"]]["label"])}"/>',
                f"    <summary type=\"text\">{xml(l['thesis'])} {date_verb(l)} {xml(fmt_date(l['filed']))} on {xml(l['_proc']['plain_name'])}; {xml(m.rec_phrase(l))}; {xml(m.status_label(l).lower())}.</summary>",
                "  </entry>"]
    out.append("</feed>")
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------------- driver

# ----------------------------------------------------------------------------- exports
def public_letter(l):
    """A letter record without the renderer's private fields, plus its site URL."""
    out = {k: v for k, v in l.items() if not k.startswith("_")}
    out["url"] = f"{SITE}/letters/{l['slug']}/"
    out["pdf_url"] = SITE + l["pdf"] if l.get("pdf") else None   # null: filed as comment-box text, no attachment
    out["identifiers"] = letter_identifiers(l)   # every official number for this letter; the search palette reads it
    return out


def gen_letters_json(m):
    data = {
        "_generated": "render_letters.py from scripts/letters_registry.json; do not edit",
        "site": SITE,
        "verified_on": m.verified_on,
        "outcome_states": m.reg["_meta"]["outcome_states"],
        "recommendation_statuses": m.reg["_meta"]["recommendation_statuses"],
        "letters": [{**public_letter(l), "recommendations": [{**r, "status": m.rec_status(l, r)} for r in l["recommendations"]]} for l in m.filing_order()],
        "proceedings": m.procs,
        "watch": m.current_watch(),
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def gen_recs_csv(m):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["letter_number", "letter_slug", "letter_title", "agency", "filed", "proceeding",
                "docket", "rec_n", "rec_id", "ask", "text", "topics", "status", "status_note", "url", "refs"])
    for l in m.filing_order():
        for r in l["recommendations"]:
            w.writerow([l["number"] or "", l["slug"], l["title"], l["agency"], l["filed"], l["proceeding"],
                        l["docket"]["label"], r["n"], r["id"], r.get("ask", ""), r["text"],
                        " ".join(r.get("topics", [])), m.rec_status(l, r), r.get("status_note", "") or "",
                        f"{SITE}/letters/{l['slug']}/#{r['id']}", r.get("refs", "")])
    return buf.getvalue()


# ----------------------------------------------------------------------------- tracker
def is_collection(kind):
    """A collection of forms under the Paperwork Reduction Act: it ends with an approval, never with a rule."""
    return "paperwork reduction act" in (kind or "").lower()


def tracker_watch(m):
    """The tracker's own dates to come (trackers.genius-act.watch), not yet past at the registry's date. The hub keeps its
    general list: until 2026-12-30 the tracker showed that one, and its first date belonged to a CFTC collection."""
    own = (m.tracker or {}).get("watch")
    return sorted((w for w in own if not_past(w["date"], m.verified_on)), key=lambda w: w["date"]) if own else m.current_watch()


def tracker_rows(m):
    """One row per GENIUS Act rulemaking or collection of forms: commented proceedings plus uncommented actions."""
    rows = []
    for key, p in m.procs.items():
        ls = [l for l in m.filing_order() if l["proceeding"] == key]
        if not ls or not any(l["cycle"] == "genius" for l in ls):
            continue
        opens = sorted(l["comment_period"].get("open") for l in ls if l["comment_period"].get("open"))
        closes = sorted(l["comment_period"].get("close") for l in ls if l["comment_period"].get("close"))
        o = p["outcome"]
        rows.append({"key": key, "agency": ls[0]["agency"], "agency_long": p["agency"], "name": p["name"],
                     "identifier": p["identifier"], "fr": p.get("fr"),
                     "kind": "Final rule" if o["state"] == "final" and p["kind"] == "Proposed rule" else p["kind"], "url": p.get("url"),
                     "fr_label": "proposed at " if o["state"] == "final" and p["kind"] == "Proposed rule" else "",
                     "published": opens[0] if opens else None, "comment_close": closes[-1] if closes else None,
                     "comment_close_note": None, "state": o["state"],
                     "status_label": o.get("status_label") or STATE_LABEL[o["state"]],
                     "note": o.get("note"), "sources": o.get("sources", []), "final_action": o.get("final_action"),
                     "also_identifiers": p.get("also_identifiers") or [], "data_identifiers": proceeding_identifiers(p),
                     "collection": is_collection(p["kind"]), "effective": o.get("effective"), "effective_text": effective_text(o),
                     "verified_on": max(m.verified_on, o.get("verified_on") or m.verified_on), "letters": ls, "commented": True})
    for a in (m.tracker or {}).get("actions", []):
        o = a["outcome"]
        rows.append({"key": a["key"], "agency": a["agency"], "agency_long": a["agency_long"], "name": a["name"],
                     "identifier": a["identifier"], "fr": a.get("fr"), "kind": a["kind"], "url": a.get("url"),
                     "published": a.get("published"), "comment_close": a.get("comment_close"),
                     "comment_close_note": a.get("comment_close_note"), "state": o["state"],
                     "status_label": o.get("status_label") or STATE_LABEL[o["state"]],
                     "note": o.get("note"), "sources": o.get("sources", []), "final_action": o.get("final_action"),
                     "also_identifiers": a.get("also_identifiers") or [], "data_identifiers": proceeding_identifiers(a),
                     "collection": is_collection(a["kind"]), "effective": o.get("effective"), "effective_text": effective_text(o),
                     "verified_on": max(m.verified_on, o.get("verified_on") or m.verified_on), "letters": [], "commented": False})
    rows.sort(key=lambda r: (r["published"] or "9999", r["name"]))
    return rows


def tracker_letter_cell(m, l):
    """One filed letter in the tracker: its page by name, its filing date and, once the agency has posted it, the posted copy."""
    label, title = m.number_label(l), l["short_title"]
    # A title that already opens with its label ("Open letter on the OCC ...") is shown alone:
    # the label and a colon in front of it read "Open letter: Open letter on ...".
    name = esc(title) if title.lower().startswith(label.lower()) else f"{esc(label)}: {esc(title)}"
    link = f'<a href="/letters/{attr(l["slug"])}/">{name}</a>'
    filed = f'{date_verb(l).lower()} {esc(fmt_date(l["filed"]))}'
    channel = l["docket"].get("channel") or ""
    if l.get("series") == "open":
        pass  # published on the site, not filed: no posted copy and no filing channel to name
    elif l["docket"].get("comment_url"):
        filed += f'<br><a href="{attr(l["docket"]["comment_url"])}" target="_blank" rel="noopener noreferrer">posted comment</a>'
    elif "email" in channel:
        filed += " by email"
    return f'<span class="tracker-letter">{link}<br><span class="letters-outcome-id">{filed}</span></span>'


def split_name(name):
    """'OCC: GENIUS Act implementation ...' -> ('OCC', 'GENIUS Act implementation ...')."""
    if ": " in name:
        head, tail = name.split(": ", 1)
        return head, tail
    return None, name


def gen_tracker(m):
    t = m.tracker
    rows = tracker_rows(m)
    n_coll = sum(1 for r in rows if r["collection"])
    n_rules = len(rows) - n_coll
    n_comm = sum(1 for r in rows if r["commented"])
    n_open = sum(1 for r in rows if r["state"] == "open")
    # Two proposals can end in one final rule, and an approval of forms is no rule, so the rules are counted by their text.
    n_final = len({(r.get("final_action") or {}).get("ref") or r["key"] for r in rows if r["state"] == "final" and not r["collection"]})
    n_approved = sum(1 for r in rows if r["state"] == "final" and r["collection"])
    n_pending = sum(1 for r in rows if r["state"] == "closed-pending")
    # An open letter is published, never filed, so it is not one of the "comments filed".
    n_letters = sum(1 for r in rows for l in r["letters"] if l.get("series") != "open")
    n_open_letters = sum(1 for r in rows for l in r["letters"] if l.get("series") == "open")
    filed = f"{n_letters} comments filed" + (
        f", {word(n_open_letters)} open {'letter' if n_open_letters == 1 else 'letters'}" if n_open_letters else "")
    bits = [f"{n_rules} rulemakings and {n_coll} collections of forms", f"{n_comm} with a program letter ({filed})", f"{n_open} open for comment",
            f"{n_pending} awaiting final action", plural(n_final, "final rule"), f"{plural(n_approved, 'collection')} approved"]
    out = [f'<p class="letters-meta-strip">{" &middot; ".join(esc(b) for b in bits)}</p>',
           f'<p class="letters-outcomes-lede">One row per rulemaking or collection of forms, in order of Federal Register publication. A collection ends with an approval by the Office of Management and Budget, not with a rule. The last column links each comment the program filed, with its filing date and, once the agency has posted it, the posted copy, and any open letter the program published on a final rule, with its date; the other rows are listed so the implementation picture is complete. Status as of {esc(fmt_date(m.verified_on))}; program letters are added as they are filed.</p>',
           '<div class="letters-timeline-table" role="region" aria-label="GENIUS Act rulemakings">',
           '  <table class="letters-timeline letters-outcomes letters-stackable tracker-table">',
           "    <thead>",
           "      <tr><th>Rule or collection</th><th>Notice published</th><th>Comments</th><th>Status</th><th>Program letter</th></tr>",
           "    </thead>",
           "    <tbody>"]
    for r in rows:
        head, tail = split_name(r["name"])
        agency = esc(head or r["agency"])
        hover = r["identifier"] + (f"; {r.get('fr_label', '')}{r['fr']}" if r.get("fr") else "")
        title = (f'<a href="{attr(r["url"])}" target="_blank" rel="noopener noreferrer"{title_attr(hover)}>{esc(tail)}</a>'
                 if r.get("url") else f'<span{title_attr(hover)}>{esc(tail)}</span>')
        if r["comment_close"]:
            # By the date, not the state: an interim final rule is in effect and still taking comments.
            comments = ("open until " if not_past(r["comment_close"], m.verified_on) else "closed ") + fmt_date(r["comment_close"])
            if r.get("comment_close_note"):
                comments += f' <span class="letters-outcome-id">({esc(r["comment_close_note"])})</span>'
        else:
            comments = "n/a"
        status = f'<span class="status-chip status-chip--{attr(STATE_CLASS.get(r["state"], "pending"))}">{esc(r["status_label"])}</span>'
        if r.get("final_action"):
            status += f'<br><span class="letters-outcome-id">{final_action_text(r["final_action"])}</span>'
        if r.get("effective_text"):
            status += f'<br><span class="letters-outcome-id">{esc(r["effective_text"])}</span>'
        if r["letters"]:
            letters = "".join(tracker_letter_cell(m, l) for l in r["letters"])
        else:
            letters = '<span class="tracker-none">none filed</span>'
        idents = " | ".join(unique(r["data_identifiers"] + [i for l in r["letters"] for i in letter_identifiers(l)]))
        # data-effective: the page's "In effect" filter compares it with the reader's own date
        out += ["      <tr" + (' class="tracker-row--commented"' if r["commented"] else "")
                + (f' data-effective="{attr(r["effective"])}"' if r.get("effective") else "") + f' data-identifiers="{attr(idents)}">',
                f'        <td data-label="Rulemaking"><span class="tracker-agency">{agency}</span> {title}<br><span class="letters-outcome-id">{esc(r["kind"])}</span></td>',
                f'        <td data-label="Notice published">{esc(fmt_date(r["published"])) if r["published"] else "n/a"}</td>',
                f'        <td data-label="Comments">{comments}</td>',
                f'        <td data-label="Status">{status}</td>',
                f'        <td data-label="Program letter">{letters}</td>',
                "      </tr>"]
        note = visible_note(r.get("note"))
        if note:
            srcs = " ".join(source_link(s_) for s_ in r.get("sources", []))
            out.append(f'      <tr class="letters-outcome-note"><td colspan="5">{esc(note)}{(" " + srcs) if srcs else ""}</td></tr>')
    out += ["    </tbody>", "  </table>", "</div>"]
    st = (t or {}).get("statute")
    if st:
        out.append('<h2 id="statutory-frame">Statutory frame</h2>')
        out.append('<ul class="letters-watch tracker-statute">')
        out.append(f'  <li><time datetime="{attr(st["enacted"])}">{esc(fmt_date(st["enacted"]))}</time>: {esc(st["name"])} signed into law.</li>')
        out.append(f'  <li><time datetime="{attr(st["rulemaking_deadline"])}">{esc(fmt_date(st["rulemaking_deadline"]))}</time>: statutory rulemaking deadline. {esc(st.get("rulemaking_deadline_note", ""))}</li>')
        out.append(f'  <li>Effective date: {esc(st["effective_note"])}</li>')
        out.append(f'  <li><time datetime="{attr(st["dasp_restriction"])}">{esc(fmt_date(st["dasp_restriction"]))}</time>: {esc(st["dasp_restriction_note"])}</li>')
        srcs = " ".join(source_link(s_) for s_ in st.get("sources", []))
        if srcs:
            out.append(f'  <li class="tracker-statute__source">Text: {srcs}</li>')
        out.append("</ul>")
    states = (t or {}).get("states")
    if states:
        out.append(f'<h2 id="state-laws">{esc(states["title"])}</h2>')
        out.append(f'<p class="letters-outcomes-lede">{esc(states["note"])}</p>')
        out.append('<ul class="letters-watch">')
        for s_ in states["laws"]:
            out.append(f'  <li><strong>{esc(s_["state"])}</strong>: {esc(s_["text"])} ({" ".join(source_link(x, "source") for x in s_["sources"])})</li>')
        out.append("</ul>")
    # Next dates sit above the table: what happens next is the first thing a reader of a tracker wants.
    watch = tracker_watch(m)
    if watch:
        head = ['<h2 id="next-dates">Next dates</h2>', '<ul class="letters-watch">']
        for w in watch:
            srcs = " ".join(source_link(s_, "source") for s_ in w.get("sources", []))
            head.append(f'  <li><time datetime="{attr(w["date"])}">{esc(fmt_date(w["date"]))}</time>: {esc(w["text"])}{(" (" + srcs + ")") if srcs else ""}</li>')
        head.append("</ul>")
        at = out.index('<div class="letters-timeline-table" role="region" aria-label="GENIUS Act rulemakings">')
        out[at:at] = head
    out.append(f'<p class="letters-asof">Last checked {esc(fmt_date(m.verified_on))}. The same rows are published as <a href="/trackers/genius-act/genius-act.json">JSON</a>; the program\'s own letters and their outcomes are on the <a href="/letters/#program-outcomes">letters page</a>.</p>')
    return out


def gen_tracker_jsonld(m):
    rows = tracker_rows(m)
    items = []
    for i, r in enumerate(rows, 1):
        item = {"@type": "Legislation", "name": r["name"], "legislationIdentifier": r["identifier"],
                "legislationType": r["kind"],
                "publisher": {"@type": "GovernmentOrganization", "name": r["agency_long"]}}
        # a row that ended in a final rule carries that rule's address and date, not the proposal's
        rule = (r.get("final_action") or {}) if r["kind"] == "Final rule" else {}
        url, date = rule.get("url") or r.get("url"), rule.get("date") or r.get("published")
        if url:
            item["url"] = url
        if date:
            item["datePublished"] = date
        items.append({"@type": "ListItem", "position": i, "item": item})
    data = {"@context": "https://schema.org", "@type": "ItemList",
            "name": "GENIUS Act implementing rulemakings and collections of forms",
            "description": f"Implementing rulemakings under the GENIUS Act, and the collections of forms that go with them, with publication date, comment close and status, as of {m.verified_on}.",
            "url": f"{SITE}/trackers/genius-act/", "numberOfItems": len(items), "itemListElement": items}
    text = json.dumps(data, indent=2, ensure_ascii=False)
    return ['<script type="application/ld+json">'] + text.split("\n") + ["</script>"]


def gen_tracker_json(m):
    rows = []
    for r in tracker_rows(m):
        rows.append({"key": r["key"], "agency": r["agency"], "agency_long": r["agency_long"], "name": r["name"],
                     "identifier": r["identifier"], "federal_register": r.get("fr"), "also_identifiers": r.get("also_identifiers") or [],
                     "kind": r["kind"], "entry_type": "collection of forms" if r["collection"] else "rulemaking", "url": r.get("url"),
                     "published": r["published"], "effective": r.get("effective"), "verified_on": r["verified_on"], "comment_close": r["comment_close"],
                     "comment_close_note": r.get("comment_close_note"), "status_state": r["state"],
                     "status_label": r["status_label"], "note": r.get("note"), "sources": r.get("sources", []),
                     "final_action": r.get("final_action"),
                     "program_letters": [{"number": l["number"], "slug": l["slug"], "filed": l["filed"],
                                          "series": l["series"],   # "open": an open letter, dated, never filed
                                          "url": f"{SITE}/letters/{l['slug']}/",
                                          "posted_comment_url": l["docket"].get("comment_url")} for l in r["letters"]]})
    data = {"_generated": "render_letters.py from scripts/letters_registry.json; do not edit",
            "title": (m.tracker or {}).get("title"), "url": f"{SITE}/trackers/genius-act/",
            "verified_on": m.verified_on, "statute": (m.tracker or {}).get("statute"),
            "status_states": m.reg["_meta"]["outcome_states"], "rulemakings": rows,
            "watch": tracker_watch(m), "states": (m.tracker or {}).get("states")}
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# An internal paper id (A1, A2, B2, C4, ...) is how the research workflow names a paper; a reader
# of the public site cannot resolve one, so it never belongs in a paper label or in a letter
# page's framework and paper tags. Measured 2026-10-15 before this check existed: 46 leaks on 18
# of the 22 letter pages ("MVEP (A2)" alone 27 times), copied from the registry labels into the
# Related cards and from the letter-page skill's example into the hand-written tags.
PAPER_ID_RE = re.compile(r"\(\s*[A-D][1-9]\d?\b[^)]*\)")
TAGS_RE = re.compile(r'<div class="paper-audience-tags"[^>]*>(.*?)</div>', re.S)


def check_frameworks_and_papers(letters, frameworks, framework_papers, pages):
    """Problems with each letter's frameworks and paper links. Pure, so --selftest can drive it.

    1. every framework a letter lists is in the frameworks map (a topic or a method, such as
       "measurement", is not a framework, and would otherwise surface as a hub filter chip);
    2. a letter that applies a framework links the paper that defines it (framework_papers),
       so a page reading "Framework: CLII" also links Routing the Dollar;
    3. no paper label carries an internal paper id;
    4. the page's hand-written tags carry no internal paper id and link every paper the
       registry lists, so the tags and the generated Related cards cannot disagree.
    """
    problems = []
    for l in letters:
        rel = f"letters/{l['slug']}/index.html"
        papers = l.get("papers") or []
        urls = [p["url"] for p in papers]
        for f in l["frameworks"]:
            if f not in frameworks:
                problems.append(f"registry: {l['slug']} lists framework {f!r}, which is not in the frameworks "
                                f"map ({', '.join(frameworks)}); a topic or method is not a framework")
            home = framework_papers.get(f)
            if home and home not in urls:
                problems.append(f"registry: {l['slug']} applies {frameworks.get(f, f)} but does not list "
                                f"its defining paper {home}")
        for p in papers:
            if PAPER_ID_RE.search(p["label"]):
                problems.append(f"registry: {l['slug']} paper label {p['label']!r} carries an internal paper id")
        page = pages.get(l["slug"])
        if not page:
            continue
        mt = TAGS_RE.search(page)
        if not mt:
            if papers:
                problems.append(f"{rel}: no paper-audience-tags block, so the registry's paper links have no tags")
            continue
        tags = mt.group(1)
        for hit in PAPER_ID_RE.findall(re.sub(r"<[^>]+>", "", tags)):
            problems.append(f"{rel}: the framework and paper tags carry an internal paper id {hit!r}")
        for u in urls:
            if f'href="{u}"' not in tags:
                problems.append(f"{rel}: the framework and paper tags do not link {u}, which the registry lists")
    return problems


def explorer_case(drop=None):
    """The explorer generator over three synthetic letters. Returns its problems, plus one when the rows do not total the
    registry, a part of the total is left unmarked, or a second render changes the text."""
    from types import SimpleNamespace as NS
    def letter(slug, agency, series, n_recs, topic):
        return {"slug": slug, "agency": agency, "agencies": [agency], "agency_display": agency, "series": series, "cycle": "c-" + series,
                "proceeding": slug, "filed": "2026-04-10", "number": 1, "frameworks": ["mvep"], "rec_count": n_recs if series == "federal" else 0,
                "recommendations": [{"topics": [topic]}] * n_recs}
    fed = [letter("a", "SEC", "federal", 120, "reserves"), letter("b", "OCC", "federal", 30, "capital")]
    intl = letter("c", "FSB", "international", 5, "other")
    ex = {"agencies": {k: {"name": k, "topics": "t", "note": "n"} for k in ("SEC", "OCC")},
          "topics": {k: {"label": k, "note": "n"} for k in ("reserves", "capital")}, "international_note": "n",
          "agency_tiles": [{"label": "x", "agencies": ["OCC"], "sub": "s"}], "cycle_tiles": [{"label": "x", "cycles": ["c-federal"], "sub": "s"}]}
    # One prudential tag is enough for the tile's first line, so give the second line one as well.
    fed.append(letter("d", "OCC", "federal", 1, "redemption"))
    fed.append(letter("e", "OCC", "federal", 1, "deposit insurance"))
    ex["topics"].update({k: {"label": k, "note": "n"} for k in ("redemption", "deposit insurance")})
    if drop == "agency":
        del ex["agencies"]["OCC"]
    if drop == "topic":
        del ex["topics"]["reserves"]
    if drop == "agency":
        ex["agency_tiles"] = []
    m = NS(reg={"explorers": ex}, federal=fed, letters=fed + [intl], n_federal=len(fed), n_recs=sum(l["rec_count"] for l in fed),
           filing_order=lambda: fed + [intl], cycles={"c-federal": {"label": "F", "order": 1, "blurb": "b"},
                                                     "c-international": {"label": "I", "order": 2, "blurb": "b"}})
    problems = []
    blocks = gen_explorers(m, problems)
    js = "\n".join(f"  /* letters:{n} START */\n  x\n  /* letters:{n} END */" for n in blocks if not (drop == "region" and n == "explorer-topics"))
    for _ in range(2):
        before = js
        for name, body in blocks.items():
            js = stamp_js(js, name, body, problems)
        if drop == "region":
            return problems
    if blocks:
        rows = "\n".join(blocks["explorer-agencies"])
        parts = [ln for b in blocks.values() for ln in b if "120 rec" in ln]
        if (sum(int(n) for n in re.findall(r"· (\d+) recommendation", rows)) != 152 or js != before
                or not parts or any("count-guard-ignore" not in ln for ln in parts)):
            problems.append("the explorer rows do not total the registry, or a part of the total is unmarked, or a second render moved")
    return problems


def selftest():
    """Prove each frameworks-and-papers check can FAIL on a synthetic bad case, and passes a good one.
    Also prove the filed-date chip is written from the registry and fires on a page without one."""
    fw = {"mvep": "MVEP", "clii": "CLII"}
    fp = {"mvep": "/papers/mvep/", "clii": "/papers/routing-the-dollar/"}
    good_papers = [{"kind": "paper", "label": "MVEP", "url": "/papers/mvep/"},
                   {"kind": "paper", "label": "Routing the Dollar", "url": "/papers/routing-the-dollar/"}]
    good_page = ('<div class="paper-audience-tags"><span>Framework: CLII</span>'
                 '<span>Paper: <a href="/papers/mvep/">MVEP</a></span>'
                 '<span>Paper: <a href="/papers/routing-the-dollar/">Routing the Dollar</a></span></div>')

    def run(frameworks=("mvep", "clii"), papers=None, page=good_page):
        l = {"slug": "x", "frameworks": list(frameworks), "papers": good_papers if papers is None else papers}
        return check_frameworks_and_papers([l], fw, fp, {"x": page})

    cases = [
        ("good letter passes", run(), 0),
        ("a non-framework key fires", run(frameworks=("mvep", "clii", "measurement")), 1),
        ("CLII without its paper fires", run(papers=good_papers[:1],
                                             page=good_page.replace("routing-the-dollar", "elsewhere")), 1),
        ("an id in a label fires", run(papers=[dict(good_papers[0], label="MVEP (A2)"), good_papers[1]]), 1),
        ("an id with a qualifier fires", run(page=good_page.replace(">MVEP<", ">MVEP (A7, forthcoming)<")), 1),
        ("an id in the tags fires", run(page=good_page.replace(">MVEP<", ">MVEP (A2)<")), 1),
        ("an id in the tags fires on a letter with no registry papers",
         run(frameworks=(), papers=[], page=good_page.replace(">MVEP<", ">MVEP (B2)<")), 1),
        ("a registry paper missing from the tags fires",
         run(page=good_page.replace('href="/papers/routing-the-dollar/"', 'href="/papers/other/"')), 1),
        ("a section reference is not an id", run(page=good_page.replace(">MVEP<", ">MVEP, Section 3(a)<")), 0),
        ("a correction with its day, words and source passes",
         validate_corrections([{"slug": "x", "corrections": [{"date": "2026-12-31", "text": "It is so.", "sources": [{"title": "T", "url": "https://x.org"}]}]}]), 0),
        ("a correction without a source fires", validate_corrections([{"slug": "x", "corrections": [{"date": "2026-12-31", "text": "It is so.", "sources": []}]}]), 1),
        ("a correction with a dash and no day fires twice", validate_corrections([{"slug": "x", "corrections": [
            {"text": "It is " + chr(0x2014) + " so.", "sources": [{"title": "T", "url": "https://x.org"}]}]}]), 2),
        ("a listed agency passes", check_agencies_listed([{"slug": "x", "number": 1, "agency": "IRS"}], AGENCY_ORDER), 0),
        ("the explorers total what the registry holds", explorer_case(), 0),
        ("an agency with no explorer row fires", explorer_case(drop="agency"), 1),
        ("a topic with no explorer row fires", explorer_case(drop="topic"), 1),
        ("a script.js region without its markers fires", explorer_case(drop="region"), 1),
        ("an agency missing from the filter order fires",
         check_agencies_listed([{"slug": "x", "number": 1, "agency": "BLS"}], AGENCY_ORDER), 1),
    ]

    chip_page = ('<div class="paper-badges">\n        <span class="badge">April 10, 2026</span>\n'
                 '        <span class="badge">3 recommendations</span>\n      </div>')

    def chip(page):
        probs = []
        out = sync_filed_chip(page, {"filed": "2026-04-10"}, "x", probs)
        if '<span class="badge">Filed April 10, 2026</span>' not in out:
            probs.append("filed chip not written")
        return probs

    cases += [
        ("a bare date chip is written as Filed <date>", chip(chip_page), 0),
        ("a chip already reading Filed <date> is kept", chip(chip_page.replace(">April", ">Filed April")), 0),
        ("a chip date that differs from the registry is rewritten", chip(chip_page.replace("April 10", "April 11")), 0),
        ("a page with no date chip fires", chip("<div>no chip</div>"), 2),
    ]

    # a pending recommendation on a final proceeding is unassessed, unless its note says what it still waits for
    def rec_state(status, state, note=None):
        return Model.rec_status(None, {"_outcome": {"state": state}}, {"status": status, "status_note": note})

    cases += [
        ("a bare pending recommendation on a final rule reads not yet assessed", [] if rec_state("pending", "final") == "not-assessed" else ["wrong"], 0),
        ("one whose note says what it waits for stays pending", [] if rec_state("pending", "final", "It waits for the forms.") == "pending" else ["wrong"], 0),
        ("one on an open proceeding stays pending", [] if rec_state("pending", "closed-pending") == "pending" else ["wrong"], 0),
    ]

    # an open letter is dated, not filed: its chip, its label and its phrase say so, and it is never numbered
    def open_letter_probs():
        probs = []
        out = sync_filed_chip(chip_page.replace(">April", ">Filed April"), {"filed": "2026-04-10", "series": "open"}, "x", probs)
        if '<span class="badge">Dated April 10, 2026</span>' not in out:
            probs.append("an open letter's chip does not read Dated <date>")
        opn = {"series": "open", "number": None, "rec_count": 0}
        if Model.number_label(None, opn) != "Open letter":
            probs.append(f"label {Model.number_label(None, opn)!r}")
        if Model.rec_phrase(None, opn) != "open letter":
            probs.append(f"phrase {Model.rec_phrase(None, opn)!r}")
        if Model.number_label(None, {"series": "international", "number": None}) != "International response":
            probs.append("the international label moved")
        if date_verb({"series": "federal"}) != "Filed":
            probs.append("a federal letter no longer reads Filed")
        return probs

    cases += [("an open letter reads Dated, Open letter and open letter, never Filed or a number", open_letter_probs(), 0)]
    cases += [
        ("an identifier in visible text fires", visible_proxies("<td>RIN 3064-AG19; 91 Fed. Reg. 18534</td>"), 2),
        ("an identifier in a title or data attribute does not fire",
         visible_proxies('<a title="RIN 3064-AG19" data-identifiers="91 FR 18304">FDIC issuer standards</a>'), 0),
        ("plain words do not fire", visible_proxies("<p>The section on reserves. Rule text. Comments closed.</p>"), 0),
        ("a regulation by letter, a form number and a statute by year fire",
         visible_proxies("<p>Regulation H, Form TA-2 and the 1940 Act</p>"), 3),
        ("names that are not stand-ins do not fire",
         visible_proxies("<p>Regulation Crypto Assets, Form TR and the Exchange Act</p>"), 0),
    ]

    # the homepage Latest line: written from the newest letter, refused without its text or its own link
    def home(letters):
        class M:  # the one field gen_home_latest reads
            federal = letters
        probs = []
        return probs, gen_home_latest(M, probs)

    newest = {"slug": "b", "number": 2, "filed": "2026-11-23",
              "home_latest": "a comment filed November 23. [Read the comment →](/letters/b/)"}
    older = {"slug": "a", "number": 1, "filed": "2026-11-22", "home_latest": "older. [Read](/letters/a/)"}
    good_probs, good_body = home([older, newest])
    if not good_body or '<a href="/letters/b/">Read the comment &rarr;</a>' not in good_body[0]:
        good_probs = good_probs + ["link not written"]
    escaped = home([dict(newest, home_latest="<b>x</b> [Read](/letters/b/)")])[1][0]
    offsite = home([dict(newest, home_latest="[x](https://example.com/) [Read](/letters/b/)")])[1][0]
    cases += [
        ("the newest letter's home_latest is written as the Latest line", good_probs, 0),
        ("a newest letter with no home_latest fires", home([older, dict(newest, home_latest="")])[0], 1),
        ("a home_latest that does not link its own page fires",
         home([older, dict(newest, home_latest="a comment. [Read](/letters/a/)")])[0], 1),
        ("a same-day tie goes to the higher number",
         home([dict(older, filed="2026-11-23", number=3, home_latest=""), newest])[0], 1),
        ("markup in the text is escaped, not passed through", [] if "&lt;b&gt;" in escaped else ["not escaped"], 0),
        ("an off-site link stays text", [] if 'href="https' not in offsite else ["off-site link written"], 0),
    ]
    # a comment period closes on its own date: derived from the as-of date, never from the clock
    def derived(want_state, want_label, state="open", close="2026-11-30", verified="2026-12-14",
                registry="2026-11-05", kind="Proposed rule"):
        class M:  # the one field _close_if_past reads
            verified_on = registry
        o = {"state": state, "status_label": "Comment period open", "verified_on": verified}
        Model._close_if_past(M, o, close, kind)
        return [] if (o["state"], o["status_label"]) == (want_state, want_label) else [f"{o['state']}: {o['status_label']}"]

    closed_label = "Comment period closed; final action pending"
    cases += [
        ("an open period past its close at the as-of date reads closed", derived("closed-pending", closed_label), 0),
        ("a period on its last day stays open", derived("open", "Comment period open", verified="2026-11-30"), 0),
        ("the registry date counts when the proceeding has none",
         derived("closed-pending", closed_label, verified=None, registry="2026-12-14"), 0),
        ("a period still open at the as-of date stays open, whatever the clock says",
         derived("open", "Comment period open", verified="2026-11-29"), 0),
        ("a period with no close date stays open", derived("open", "Comment period open", close=None), 0),
        ("a final action is never derived away", derived("final", "Comment period open", state="final"), 0),
        ("a change in effect on filing waits for no decision",
         derived("closed", "In effect; comments closed", kind="Exchange rule change, effective on filing"), 0),
        ("a meeting waits for no decision", derived("closed", "Statements closed", kind="Advisory committee meeting"), 0),
        ("a wrong derived label fires", derived("closed-pending", "Final action issued"), 1),
    ]
    # the sentences written by hand follow the badge: past once the period closed at the as-of date, and not before
    def tense(text, want, close="2026-12-08", asof="2026-12-14"):
        got = sync_comment_tense(text, close, asof)
        return [] if got == want else [got]

    rec = '<li id="rec-6">posted three weeks before the comment period closes, leaving three weeks</li>'
    block = "<!-- letters:related START --><p>Comments are due December 1, 2026.</p><!-- letters:related END -->"
    cases += [
        ("a due date that has passed reads were due", tense("Comments are due December 8, 2026.", "Comments were due December 8, 2026."), 0),
        ("a due date on the as-of date stays", tense("Comments are due December 14, 2026.", "Comments are due December 14, 2026.",
                                                     close="2026-12-14"), 0),
        ("a date with no year takes the close date's year", tense("on December 4, 2026; comments are due December 8.",
                                                                  "on December 4, 2026; comments were due December 8."), 0),
        ("a sentence with no date follows the letter's close date", tense("the day before comments are due.", "the day before comments were due."), 0),
        ("another proceeding's later date on the page stays", tense("Comments are due January 25, 2027.", "Comments are due January 25, 2027."), 0),
        ("days before the period closes move with it", tense("nine days before the comment period closes.",
                                                            "nine days before the comment period closed."), 0),
        ("an open period keeps closes", tense("before the comment period closes.", "before the comment period closes.", close="2026-12-23"), 0),
        ("a letter with no close date is left alone", tense("Comments are due December 8, 2026.", "Comments are due December 8, 2026.", close=None), 0),
        ("a generated block is left alone", tense(block, block), 0),
        ("a recommendation keeps the filed letter's words", tense(rec, rec), 0),
        ("a sentence left in the wrong tense fires", tense("Comments are due December 8, 2026.", "Comments are due December 8, 2026."), 1),
    ]
    bad = [(name, len(got), want) for name, got, want in cases if len(got) != want]
    for name, got, want in bad:
        print(f"render_letters selftest: FAIL {name}: {got} problem(s), wanted {want}", file=sys.stderr)
    if not bad:
        print(f"render_letters selftest: OK ({len(cases)} cases)")
    return 1 if bad else 0


# What a reader must not see on a generated surface: the census of identifier shapes. A number here belongs in the
# registry as data, in a title or data attribute, or in a letter page's Official references block.
VISIBLE_PROXY_RE = re.compile(
    r"\bRIN\s*\d{4}-[A-Z]{2}\d{2}\b"
    r"|\bDocket(?:\s+No\.?)?\s+[A-Z0-9][\w.-]*\d[\w-]*"
    r"|\bFile\s+(?:No\.?|Number)\s+[\w.-]+"
    r"|\b(?:OCC|FINCEN|TREAS-DO|NCUA|CFTC|FDIC)-20\d\d-\d{3,4}(?:-\d{4})?\b|\bS7-20\d\d-\d+\b|\bR-1[89]\d\d\b|\b4-927\b|\bDSP-3\b"
    r"|\b(?:AG|AF|AB|AC|AH)\d{2}\b"
    r"|\b\d{2,3}\s+(?:Fed\.\s*Reg\.|FR)\s+\d{3,6}\b"
    r"|\b\d{1,2}\s+(?:CFR|C\.F\.R\.|U\.S\.C\.|USC)\b"
    r"|\b[Ss]ections?\s+\d[\w.()-]*|\b[Ss]ec\.\s+\d[\w.()-]*|§+\s*\d[\w.()-]*"
    r"|\bRules?\s+\d{2,4}[\w()-]*"
    r"|\bRelease\s+Nos?\.?\s*[\w-]+|\bOMB\s+(?:[Cc]ontrol\s+)?(?:No\.?\s*|[Nn]umber\s*)?\d{4}-\d{4}|\b3038-0076\b|\b34-\d{6}\b"
    r"|\bInterpretive Letter\s*(?:No\.\s*|#)?\d+"
    r"|\bReg(?:ulation)?\.?\s+(?:[A-Z]|NMS)\b"
    r"|\bForm\s+[A-Z0-9]+-[A-Z0-9]+\b"
    r"|\b(?:1[89]|20)\d\d Act\b")


def visible_proxies(fragment):
    """Identifier-shaped strings in what a reader sees: tags (so title and data attributes) and scripts removed."""
    text = re.sub(r"<script.*?</script>|<!--.*?-->", " ", fragment, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return VISIBLE_PROXY_RE.findall(html.unescape(text))


def check_visible_proxies(fragment_lines, where, problems):
    for hit in unique(visible_proxies("\n".join(fragment_lines))):
        problems.append(f"{where}: identifier {hit!r} in visible text; give the plain words and keep the number as data "
                        "(see scripts/plain_language_glossary.json)")


def check_letter_reading_order(page, rel, problems):
    """Docket summary and macro context, then thesis and recommendations, then docket details."""
    if 'id="letter-title"' not in page:
        return

    def at(token):
        return page.find(token)

    thesis = at('class="paper-thesis"')
    abstract = at('class="paper-abstract"')
    record = at('class="letter-record"')
    meta = at('class="paper-metadata-strip"')
    badge = at("letters:status-badge START")
    outcome = at("letters:outcome START")
    related = at("letters:related START")
    title = at('id="letter-title"')
    missing = [name for name, pos in (
        ("thesis", thesis), ("abstract", abstract), ("docket record", record),
        ("metadata strip", meta), ("status badge", badge), ("outcome", outcome),
        ("related", related)) if pos < 0]
    if missing:
        problems.append(f"{rel}: missing {', '.join(missing)}")
        return
    if badge < title:
        problems.append(f"{rel}: status badge is above the title; it belongs in the docket record")
    if meta < thesis:
        problems.append(f"{rel}: docket details should follow the thesis, inside the docket record")
    if not (thesis < abstract < record <= meta and record < badge < outcome < related):
        problems.append(f"{rel}: reading order should be summary and context, thesis, recommendations, then docket details and status")
    lead = at('class="letter-lead"')
    if lead >= 0 and lead > thesis:
        problems.append(f"{rel}: docket summary and macro context should precede the thesis")
    if "letter-background" in page:
        problems.append(f"{rel}: docket summary is still collapsed under letter-background")
    if ">Program role<" in page:
        problems.append(f"{rel}: Program role should be the macro context section above the thesis")


def check_hub_reading_order(text, problems):
    summary = text.find('id="program-summary"')
    context = text.find('id="program-context"')
    letters = text.find('id="the-letters"')
    outcomes = text.find('id="program-outcomes"')
    if not (0 <= summary < context < letters < outcomes):
        problems.append("letters/index.html: docket summary and macro context should precede the letters; docket details and status should follow")
    if summary != text.rfind('id="program-summary"'):
        problems.append("letters/index.html: duplicate program-summary")


def verify_registry_against_pages(m, problems):
    problems.extend(check_frameworks_and_papers(m.letters, m.frameworks, m.framework_papers, m.pages))
    problems.extend(validate_corrections(m.letters))
    problems.extend(check_agencies_listed(m.letters, AGENCY_ORDER))
    for l in m.letters:
        rel = f"letters/{l['slug']}/index.html"
        page = m.pages.get(l["slug"])
        if page is None:
            problems.append(f"{rel}: page missing for registry entry")
            continue
        mm = re.search(r'"datePublished": "([^"]+)"', page)
        if mm and mm.group(1) != l["filed"]:
            problems.append(f"{rel}: datePublished {mm.group(1)} differs from registry filed {l['filed']}")
        for r in l["recommendations"]:
            if f'<li id="{r["id"]}">' not in page:
                problems.append(f"{rel}: recommendation anchor id=\"{r['id']}\" not found (registry lists {l['rec_count']})")
        for name in ("status-badge", "outcome", "official-references", "related"):
            if region_bounds(page.split("\n"), name) is None:
                problems.append(f"{rel}: missing region letters:{name}")
        check_letter_reading_order(page, rel, problems)
    hub_path = os.path.join(m.root, HUB_REL)
    if os.path.isfile(hub_path):
        check_hub_reading_order(read(hub_path), problems)
    counted = sum(l["rec_count"] for l in m.federal)
    listed = sum(len(l["recommendations"]) for l in m.federal)
    if counted != listed:
        problems.append(f"registry: rec_count total {counted} differs from listed recommendations {listed}")


# ----------------------------------------------------------------------------- homepage
def newest_federal(m):
    """The federal letter the homepage calls Latest: the last filed, the higher number breaking a same-day tie."""
    return max(m.federal, key=lambda l: (l["filed"], l["number"] or 0))


def home_latest_html(text):
    """A home_latest text as HTML: everything escaped, each [label](/path/) a link, a right arrow written &rarr;."""
    out, pos = [], 0
    for mm in HOME_LINK_RE.finditer(text):
        out.append(esc(text[pos:mm.start()]))
        out.append(f'<a href="{attr(mm.group(2))}">{esc(mm.group(1))}</a>')
        pos = mm.end()
    out.append(esc(text[pos:]))
    return "".join(out).replace("→", "&rarr;")


def gen_home_latest(m, problems):
    """The homepage's "Latest:" line, from the newest federal letter's home_latest text, or None (and a problem).

    It is written in the same render as the letter count, so the two cannot disagree. Before 2026-11-23 the line was
    hand-written and stayed on letter 27 after letters 28 and 29 were published. The newest letter must carry the
    text, and the text must link that letter's own page."""
    l = newest_federal(m)
    text = (l.get("home_latest") or "").strip()
    if not text:
        problems.append(f"registry: the newest federal letter, No. {l['number']} ({l['slug']}), has no home_latest: write "
                        f"its homepage 'Latest:' line there, linking [Read the comment →](/letters/{l['slug']}/)")
        return None
    if f"](/letters/{l['slug']}/)" not in text:
        problems.append(f"registry: home_latest of No. {l['number']} does not link its own page /letters/{l['slug']}/")
    return [f'<p style="margin-top:.8rem"><strong>Latest:</strong> {home_latest_html(text)}</p>']


# Registry figures that script.js types by hand, in its data catalog and contact explorers. The GENIUS Act tracker's
# own explorer reads genius-act.json instead; these badges cannot, so each shape must carry the figure the registry
# gives and must occur at least the listed number of times (a rewording that drops a shape fails rather than silently
# switching its check off). On 2026-12-13 the badges read 14 rulemakings and 153 rows against a registry of 18 and 303.
SCRIPT_JS_REL = "script.js"


def script_js_count_shapes(m):
    rows = tracker_rows(m) if m.tracker else []
    n_rows = len(rows) if m.tracker else None
    n_coll = sum(1 for r in rows if r["collection"]) if m.tracker else None
    n_rules = n_rows - n_coll if m.tracker else None
    n_csv = sum(len(l["recommendations"]) for l in m.letters)
    return [("GENIUS tracker rulemakings (data catalog badge)", re.compile(r"JSON · (\d+) rulemakings"), n_rules, 1),
            ("GENIUS tracker collections (data catalog badge)", re.compile(r"rulemakings \+ (\d+) collections"), n_coll, 1),
            ("GENIUS tracker rulemakings (contact explorer)", re.compile(r"\b(\d+) GENIUS rulemakings"), n_rules, 1),
            ("GENIUS tracker entries (quick-jump title)", re.compile(r"Rulemaking Tracker \((\d+) Implementing Actions\)"), n_rows, 1),
            ("recommendation CSV rows (data catalog badge)", re.compile(r"CSV · (\d+) rows"), n_csv, 1),
            ("federal letters (data catalog badge)", re.compile(r"JSON · (\d+) federal \+"), m.n_federal, 1),
            ("international responses (data catalog badge)", re.compile(r"federal \+ (\d+) international \+"),
             sum(1 for l in m.letters if l["series"] == "international"), 1),
            ("open letters (data catalog badge)", re.compile(r"international \+ (\d+) open letter"),
             sum(1 for l in m.letters if l["series"] == "open"), 1)]


def check_script_js_counts(m, problems):
    path = os.path.join(m.root, SCRIPT_JS_REL)
    if not os.path.isfile(path):
        return
    text = read(path)
    for name, rx, want, least in script_js_count_shapes(m):
        if want is None:
            continue
        found = [int(x) for x in rx.findall(text)]
        if len(found) < least:
            problems.append(f"{SCRIPT_JS_REL}: {name}: shape found {len(found)} time(s), expected at least {least}")
        for got in found:
            if got != want:
                problems.append(f"{SCRIPT_JS_REL}: {name} reads {got}; the registry gives {want}")


# The two explorers in script.js: every count, share and date below is computed from the registry, and the words come
# from its "explorers" record. Until 2026-12-22 the rows were typed by hand and still totalled 27 letters and 148
# recommendations while the registry held 59 and 296.
JS_START_TMPL = ("/* letters:{name} START (generated from scripts/letters_registry.json;"
                 " edit the registry, then: python3 scripts/render_letters.py --write) */")
JS_END_TMPL = "/* letters:{name} END */"


def js_str(s):
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ") + "'"


def js_part(line, total):
    """The line, marked count-guard-ignore when it states a three-digit recommendation count that is a part of the total:
    check_letter_count.py and its writer read a three-digit count as the program total."""
    parts = [n for n in re.findall(r"\b(\d{3}) rec(?:ommendation)?s\b", line) if int(n) != total]
    return line + (" /* count-guard-ignore: a part of the total */" if parts else "")


def js_tiles(tiles, total):
    """sumEl.innerHTML = the four summary tiles; each tile is (label, value, line below), already HTML."""
    out = ["sumEl.innerHTML ="]
    for i, (label, value, sub) in enumerate(tiles):
        tile = (f'<div class="b4-stat"><span class="b4-stat__label">{label}</span><span class="b4-stat__val">{value}</span>'
                f'<span class="b4-stat__sub">{sub}</span></div>')
        out.append(js_part("  " + js_str(tile) + (";" if i == len(tiles) - 1 else " +"), total))
    return out


def js_rows(var, rows, total):
    """var <var> = the reading list's rows; each row is (name, value, note), already HTML."""
    return ([f"var {var} = ["]
            + [js_part("  { name: " + js_str(n) + ", val: " + js_str(v) + ", note: " + js_str(t) + " }"
                       + ("," if i < len(rows) - 1 else ""), total)
               for i, (n, v, t) in enumerate(rows)]
            + ["];"])


def tally(letters, key):
    """{key: (letters, recommendations)} over `letters`."""
    out = {}
    for l in letters:
        n, r = out.get(l[key], (0, 0))
        out[l[key]] = (n + 1, r + l["rec_count"])
    return out


def and_list(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def gen_explorers(m, problems):
    """{region name: lines} for script.js, or {} when the registry has no "explorers" record."""
    ex = m.reg.get("explorers")
    if not ex:
        problems.append('registry: no "explorers" record; the letters and recommendation explorers have no source')
        return {}
    ag, cyc, topics = tally(m.federal, "agency"), tally(m.federal, "cycle"), {}
    for l in m.federal:
        for rec in l["recommendations"]:
            for t in rec["topics"]:
                topics[t] = topics.get(t, 0) + 1
    for kind, have, want in (("agency", ex["agencies"], ag), ("topic", ex["topics"], topics)):
        for k in want:
            if k not in have:
                problems.append(f"registry: explorers has no row for {kind} {k!r}")
        for k in have:
            if k not in want:
                problems.append(f"registry: explorers has a row for {kind} {k!r}, which no federal letter carries")
    for kind, tiles, want in (("cycles", ex["cycle_tiles"], cyc), ("agencies", ex["agency_tiles"], ag)):
        for k in [k for t in tiles for k in t[kind] if k not in want]:
            problems.append(f"registry: explorers tile names {kind} {k!r}, which no federal letter carries")
    if problems:
        return {}
    intl = [l for l in m.filing_order() if l["series"] == "international"]
    recs = lambda n: plural(n, "recommendation")
    share = lambda n: f"{100.0 * n / m.n_recs:.1f}%"
    by_recs = sorted(ag, key=lambda k: (-ag[k][1], -ag[k][0], k))
    topic_order = sorted(topics, key=lambda k: (-topics[k], k))
    lab = lambda t: esc(ex["topics"][t]["label"])
    agency_name = lambda k: (f"{esc(ex['agencies'][k]['name'])} ({plural(ag[k][0], 'letter')}: {esc(ex['agencies'][k]['topics'])})")
    named = [a for l in m.federal for a in l["agencies"]]
    recipients = sorted(set(named), key=lambda a: (-named.count(a), a))
    # One docket for each proceeding (the same rule as check_letter_count.py's D).
    dockets = len({l["proceeding"] for l in m.federal})
    first, last = min(l["filed"] for l in m.federal), max(l["filed"] for l in m.federal)
    supplements = sum(1 for l in m.federal if l.get("supplements"))

    def applied(framework):
        n = sum(1 for l in m.federal if framework in l["frameworks"])
        others = [f"the {l['agency']} response" for l in intl if framework in l["frameworks"]]
        others += ["the open letter" for l in m.letters if l["series"] == "open" and framework in l["frameworks"]]
        return n, f"{n} of {m.n_federal} federal letters" + (f", plus {and_list(others)}" if others else "")

    clii, mvep, control = applied("clii"), applied("mvep"), applied("control-layer")
    out = {}
    tiles, rows = (lambda t: js_tiles(t, m.n_recs)), (lambda var, body: js_rows(var, body, m.n_recs))
    out["explorer-agencies"] = tiles([
        ("Federal comment letters", f"{m.n_federal} letters (+{len(intl)} international)",
         f"Filed {fmt_range(first, last)} across {dockets} dockets"),
        ("Recipient agencies", f"{len(recipients)} federal agencies", esc(", ".join(recipients))),
        ("Numbered recommendations", f"{m.n_recs} concrete asks", "Every ask indexed, most with the sources they cite"),
        ("Initial 10-day sprint", "8 letters (Apr 10 to 20)", "7 rulemakings, each on its own docket, at 6 agencies"),
    ]) + rows("aRows", [
        (agency_name(k), f"{plural(ag[k][0], 'letter')} · {recs(ag[k][1])}", esc(ex["agencies"][k]["note"])) for k in by_recs
    ] + [("International (" + esc(and_list(l["agency_display"] for l in intl)) + ")", plural(len(intl), "response"),
          esc(ex["international_note"]))])
    out["explorer-frameworks"] = tiles([
        ("CLII applied in", f"{clii[0]} of {m.n_federal} letters", "5-dimension operator regulatory intensity &amp; drift index"),
        ("MVEP applied in", f"{mvep[0]} of {m.n_federal} letters", "10-category non-compensatory product equivalence standard"),
        ("Control-layer frame", f"{control[0]} of {m.n_federal} letters", "Holds, routing defaults &amp; PCA exclusion"),
        ("AI extension (CLII-AI / MVEP-AI)", "FSB response", "Autonomous agent fleets &amp; x402 facilitator concentration"),
    ]) + rows("fRows", [
        ("CLII (Control Layer Intensity Index): 0-to-1 gateway & operator scoring across 5 dimensions", clii[1],
         "Scores where regulatory obligations attach: licensing, transparency, freeze, compliance, and geography. Stress retention is its own reading."),
        ("MVEP (Minimum Viable Equivalence Pack): 10-category buyer-side diligence gate", mvep[1],
         "Tests Legal, Operational, and Economic equivalence; applied in the program's "
         + and_list(k for k in AGENCY_ORDER if any(l["agency"] == k and "mvep" in l["frameworks"] for l in m.federal)) + " letters"),
        ("Control-Layer Mandate & On-Chain Measurement (Holds, routing defaults, PCA exclusion)", control[1],
         "Grounds supervisory triggers in directly observable contract state and PCA-corrected holder concentration"),
        ("3CRD (Three-Category Reserve Disclosure) & MGCPT (MVEP-Gated Conditional Pass-Through)",
         "OCC, Treasury & FDIC issuer standards core asks",
         "Surfaces legal claim, reserve composition, and custody location at point of use; gates FDIC pass-through on 6 MVEP categories"),
    ])
    out["explorer-cycles"] = tiles([
        (esc(t["label"]), f"{plural(sum(cyc[c][0] for c in t['cycles']), 'letter')} ({sum(cyc[c][1] for c in t['cycles'])} recs)",
         esc(t["sub"])) for t in ex["cycle_tiles"]
    ]) + rows("cRows", [
        (esc(c["label"]), f"{plural(cyc[k][0], 'letter')} · {recs(cyc[k][1])}" if k in cyc
         else plural(sum(1 for l in intl if l["cycle"] == k), "response"), esc(c["blurb"]))
        for k, c in sorted(m.cycles.items(), key=lambda kv: kv[1]["order"]) if k in cyc or any(l["cycle"] == k for l in intl)])
    prudential = [t for t in ("redemption", "insolvency and resolution", "deposit insurance", "capital") if t in topics]
    out["explorer-topics"] = tiles([
        ("Total numbered asks", f"{m.n_recs} recommendations",
         f"Across {m.n_federal - supplements} principal letters and {supplements} supplements"),
        ("Most common subjects", " · ".join(f"{lab(t)} ({topics[t]})" for t in topic_order[:2]),
         "Followed by " + and_list(f"{lab(t)} ({topics[t]})" for t in topic_order[2:4])),
        ("Prudential &amp; risk tags", " · ".join(f"{lab(t)} ({topics[t]})" for t in prudential[:2]),
         and_list(f"{lab(t)} ({topics[t]})" for t in prudential[2:])),
        ("Machine-readable export", '<a href="/letters/recommendations.csv" download="tokenization-systems-recommendations.csv" '
         'style="color:inherit;text-decoration:underline;">recommendations.csv</a>',
         "One row per ask with letter, agency, date, and anchor link"),
    ]) + rows("tRows", [(f"{i}. {lab(t)}", f"{recs(topics[t])} ({share(topics[t])})", esc(ex["topics"][t]["note"]))
                           for i, t in enumerate(topic_order, 1)])
    top = by_recs[0]
    out["explorer-recs-agencies"] = tiles([
        ("Most asks to one agency", f"{esc(ex['agencies'][top]['name'])} ({ag[top][1]} asks)", f"Across {plural(ag[top][0], 'letter')}"),
    ] + [(esc(t["label"]), " · ".join(f"{esc(ex['agencies'][k]['name'].replace('U.S. Department of the ', '').replace(' Board', ''))} ({ag[k][1]})"
                                      for k in t["agencies"]), esc(t["sub"])) for t in ex["agency_tiles"]]
    ) + rows("agRows", [(agency_name(k), f"{recs(ag[k][1])} ({share(ag[k][1])})", esc(ex["agencies"][k]["note"])) for k in by_recs])
    return out


def stamp_js(text, name, body, problems):
    """Replace the lines of script.js's region `name` with `body`, at the start marker's indent."""
    pat = re.compile(r"^([ \t]*)/\* letters:" + re.escape(name) + r" START\b.*?/\* letters:" + re.escape(name) + r" END \*/$", re.S | re.M)
    found = pat.findall(text)
    if len(found) != 1:
        problems.append(f"{SCRIPT_JS_REL}: region letters:{name} found {len(found)} time(s), expected 1")
        return text
    lines = [JS_START_TMPL.format(name=name)] + body + [JS_END_TMPL.format(name=name)]
    return pat.sub(lambda mm: "\n".join(mm.group(1) + ln for ln in lines), text)


def build(m):
    """Return {rel_path: new_text} for every generated surface, collecting problems."""
    problems = []
    outputs = {}
    verify_registry_against_pages(m, problems)
    # hub
    hub_path = os.path.join(m.root, HUB_REL)
    if os.path.isfile(hub_path):
        text = read(hub_path)
        for name, body in (("summary", gen_summary(m)), ("toolbar", gen_toolbar(m)), ("index", gen_index(m)),
                           ("outcomes", gen_outcomes(m)), ("collection-jsonld", gen_collection_jsonld(m))):
            text = stamp(text, name, body, problems, HUB_REL)
            check_visible_proxies(body, f"{HUB_REL} {name}", problems)
        outputs[HUB_REL] = text
    else:
        problems.append(f"{HUB_REL}: missing")
    # homepage "Latest:" line
    home_path = os.path.join(m.root, HOME_REL)
    if os.path.isfile(home_path):
        body = gen_home_latest(m, problems)
        if body is not None:
            outputs[HOME_REL] = stamp(read(home_path), "home-latest", body, problems, HOME_REL)
            check_visible_proxies(body, f"{HOME_REL} home-latest", problems)
    else:
        problems.append(f"{HOME_REL}: missing")
    # letter pages
    for l in m.letters:
        page = m.pages.get(l["slug"])
        if page is None:
            continue
        rel = f"letters/{l['slug']}/index.html"
        text = stamp(page, "status-badge", gen_status_badge(m, l), problems, rel)
        text = stamp(text, "outcome", gen_outcome(m, l), problems, rel)
        text = stamp(text, "official-references", gen_official_references(m, l), problems, rel)
        text = stamp(text, "related", gen_related(m, l), problems, rel)
        check_visible_proxies(gen_outcome(m, l) + gen_related(m, l), f"{rel} status", problems)
        text = sync_rec_chips(text, l)
        text = sync_filed_chip(text, l, rel, problems)
        o = l["_outcome"]
        text = sync_comment_tense(text, l["comment_period"].get("close"),
                                  max(m.verified_on, o.get("verified_on") or m.verified_on))
        outputs[rel] = text
    # recommendation index
    recs_path = os.path.join(m.root, RECS_REL)
    if os.path.isfile(recs_path):
        text = read(recs_path)
        text = stamp(text, "recommendations", gen_recommendations(m), problems, RECS_REL)
        check_visible_proxies(gen_recommendations(m), f"{RECS_REL} recommendations", problems)
        text = stamp(text, "recs-jsonld", gen_recs_jsonld(m), problems, RECS_REL)
        outputs[RECS_REL] = text
    else:
        problems.append(f"{RECS_REL}: missing (create the page skeleton with the two marker pairs)")
    outputs[FEED_REL] = gen_feed(m)
    outputs[LETTERS_JSON_REL] = gen_letters_json(m)
    outputs[RECS_CSV_REL] = gen_recs_csv(m)
    # GENIUS Act tracker
    if m.tracker:
        tracker_path = os.path.join(m.root, TRACKER_REL)
        if os.path.isfile(tracker_path):
            text = read(tracker_path)
            text = stamp(text, "tracker", gen_tracker(m), problems, TRACKER_REL)
            check_visible_proxies(gen_tracker(m), f"{TRACKER_REL} tracker", problems)
            text = stamp(text, "tracker-jsonld", gen_tracker_jsonld(m), problems, TRACKER_REL)
            outputs[TRACKER_REL] = text
        else:
            problems.append(f"{TRACKER_REL}: missing (create the page skeleton with the two marker pairs)")
        outputs[TRACKER_JSON_REL] = gen_tracker_json(m)
    check_script_js_counts(m, problems)
    # the explorers' rows in script.js
    js_path = os.path.join(m.root, SCRIPT_JS_REL)
    if os.path.isfile(js_path) and not problems:
        text = read(js_path)
        for name, body in gen_explorers(m, problems).items():
            text = stamp_js(text, name, body, problems)
            check_visible_proxies(body, f"{SCRIPT_JS_REL} {name}", problems)
            if re.search("[\\u2014\\u2013]", "\n".join(body)):
                problems.append(f"{SCRIPT_JS_REL} {name}: generated text contains an em or en dash")
        outputs[SCRIPT_JS_REL] = text
    # editorial discipline: no em or en dashes in generated text (hand-written page
    # text is out of scope here; the pre-commit hook covers it)
    for rel, text in outputs.items():
        gen = text if rel in (FEED_REL, LETTERS_JSON_REL, RECS_CSV_REL, TRACKER_JSON_REL) else "".join(re.findall(
            r"<!--\s*letters:[\w-]+ START\b.*?<!--\s*letters:[\w-]+ END\s*-->", text, flags=re.S))
        if re.search("[\\u2014\\u2013]", gen):
            problems.append(f"{rel}: generated text contains an em or en dash")
    return outputs, problems


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify (default)")
    mode.add_argument("--write", action="store_true", help="regenerate in place")
    mode.add_argument("--selftest", action="store_true",
                      help="prove the frameworks-and-papers checks can fail, then exit")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    try:
        root = repo_root()
        m = Model(root)
        outputs, problems = build(m)
    except Exception as exc:  # the guard could not run: fail open, exit 2
        print(f"render_letters: could not run: {exc}", file=sys.stderr)
        return 2
    if problems:
        for p in problems:
            print(f"render_letters: {p}", file=sys.stderr)
        return 1
    drift = []
    for rel, new in outputs.items():
        path = os.path.join(root, rel)
        old = read(path) if os.path.isfile(path) else ""
        if old != new:
            drift.append((rel, old, new))
    if args.write:
        for rel, _old, new in drift:
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new)
            print(f"render_letters: wrote {rel}")
        if not drift and not args.quiet:
            print("render_letters: everything already up to date")
        return 0
    if drift:
        for rel, old, new in drift:
            print(f"render_letters: DRIFT in {rel}", file=sys.stderr)
            if not args.quiet:
                diff = difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{rel}", f"b/{rel}", lineterm="", n=1)
                for i, line in enumerate(diff):
                    if i > 40:
                        print("   ...", file=sys.stderr)
                        break
                    print("   " + line, file=sys.stderr)
        print("render_letters: run `python3 scripts/render_letters.py --write`", file=sys.stderr)
        return 1
    if not args.quiet:
        print(f"render_letters: OK ({len(outputs)} surfaces match the registry)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
