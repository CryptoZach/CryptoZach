#!/usr/bin/env python3
"""test_check_letter_count_jsonld.py: the letter-count check reads a JSON-LD count the way the structured data states it.

WHY THIS EXISTS. A 2026-08-27 finding said check_letter_count.py strips script blocks and so cannot see JSON-LD, after
the advisory page's JSON-LD said "ten letters filed" while N was eighteen. Measured 2026-12-20, the check never stripped
anything: it reads every HTML line as raw text, JSON-LD included, and the August miss was a phrasing it did not know
until 2026-10-06. What raw text cannot read is a JSON escape, a count written "ten" + backslash-u00a0 + "letters filed"
inside a JSON-LD string. Since 2026-12-20 the check decodes JSON escapes inside each application/ld+json block before
it matches. These arms pin both halves: a plain JSON-LD count was and is read, and an escaped one is now read, with
the right number, on the right line, inside JSON-LD only.

Every arm builds its own small site (three federal letter pages and a registry), so no arm reads today's live figures.
The escaped arms fail on the check as it stood before 2026-12-20 (run with CLC_UNDER_TEST pointing at that copy); the
plain arm passes on both, which is the record that JSON-LD prose was never skipped.

Since 2026-12-22 three more arms pin the resume and PDF surfaces: the Experience bullet is read whatever words follow
"letters", a run without pypdf names each PDF it left out, and a PDF that cannot be read fails the check.

Run: python3 scripts/test_check_letter_count_jsonld.py    (exit 0 when every arm passes, 1 when any fails)
Point it at another copy of the check with CLC_UNDER_TEST=<path>. Temporary sites go under TMPDIR.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = Path(os.environ.get("CLC_UNDER_TEST", str(HERE / "check_letter_count.py")))

SLUGS = ("alpha-rule", "bravo-rule", "charlie-rule")   # N = 3 in every fixture site
BS = "\\"                                              # one backslash, so each fixture spells its JSON escape plainly


def load_tool():
    spec = importlib.util.spec_from_file_location("clc_under_test", str(TOOL))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                   # registered before it runs, as an import would be
    spec.loader.exec_module(mod)
    return mod


def page(jsonld_lines=(), body=""):
    """An HTML page whose head carries the given lines verbatim (JSON-LD blocks, typically) and whose body is `body`."""
    head = "\n".join(jsonld_lines)
    return ("<!DOCTYPE html>\n<html>\n<head>\n<title>Fixture</title>\n" + head + "\n</head>\n<body>\n" + body +
            "\n</body>\n</html>\n")


def jsonld(description, type_attr='type="application/ld+json"'):
    """A three-line JSON-LD block whose description is `description`, already spelled as JSON source text."""
    return ["<script " + type_attr + ">",
            '{"@context": "https://schema.org", "@type": "Service", "description": "' + description + '"}',
            "</script>"]


def make_site(tmp, name, advisory_html):
    site = Path(tmp) / name
    for slug in SLUGS:
        (site / "letters" / slug).mkdir(parents=True)
        (site / "letters" / slug / "index.html").write_text(page(body="<p>A comment on a proposed rule.</p>"),
                                                            encoding="utf-8")
    (site / "scripts").mkdir(parents=True)
    registry = {"letters": [{"slug": s, "series": "federal", "proceeding": "P-%d" % i, "agencies": ["AGENCY-%d" % i],
                             "rec_count": 4} for i, s in enumerate(SLUGS)]}
    (site / "scripts" / "letters_registry.json").write_text(json.dumps(registry), encoding="utf-8")
    (site / "speaker-and-advisory").mkdir(parents=True)
    (site / "speaker-and-advisory" / "index.html").write_text(advisory_html, encoding="utf-8")
    return site


def scan(clc, site):
    stats = clc.derive_program_stats(str(site))
    assert stats["n"] == len(SLUGS), "fixture N is %r, expected %d" % (stats["n"], len(SLUGS))
    mismatches, _checked, hits = clc.scan_detailed(str(site), stats)
    rel = "speaker-and-advisory/index.html"
    return [m for m in mismatches if m["file"] == rel], [h for h in hits if h["file"] == rel]


def line_of(site, needle):
    lines = (site / "speaker-and-advisory" / "index.html").read_text(encoding="utf-8").split("\n")
    found = [i + 1 for i, ln in enumerate(lines) if needle in ln]
    assert len(found) == 1, "needle %r on lines %r" % (needle, found)
    return found[0]


def letters_values(items):
    return sorted(x["value"] if "value" in x else x["found"] for x in items if x["kind"] == "letters_total")


# ---- arms --------------------------------------------------------------------------------------------------------

def arm_plain_jsonld_count_was_always_read(clc, tmp):
    """A plain JSON-LD count is read today and was before 2026-12-20: the 2026-08-27 'strips script blocks' premise."""
    site = make_site(tmp, "plain", page(jsonld("Track record: ten letters filed.")))
    mm, hits = scan(clc, site)
    assert letters_values(mm) == [10], "plain JSON-LD 'ten letters filed' not flagged: %r" % mm
    assert mm[0]["line"] == line_of(site, "ten letters filed"), "wrong line: %r" % mm
    assert not mm[0].get("jsonld_decoded"), "a line with no escape is not marked decoded: %r" % mm


def arm_escaped_nbsp_wrong_count_fails(clc, tmp):
    """ten + backslash-u00a0 + letters filed is a count of ten in the structured data, so it fails against N = 3."""
    site = make_site(tmp, "nbsp_wrong", page(jsonld("Track record: ten" + BS + "u00a0letters filed.")))
    mm, _ = scan(clc, site)
    assert letters_values(mm) == [10], "escaped JSON-LD count not flagged: %r" % mm
    assert mm[0]["line"] == line_of(site, "letters filed"), "wrong line: %r" % mm
    assert mm[0].get("jsonld_decoded") is True, "decoded mismatch not marked: %r" % mm


def arm_escaped_correct_count_reads_its_number(clc, tmp):
    """An escaped count that is right is read as a hit with its value, not skipped and not misread."""
    site = make_site(tmp, "nbsp_right", page(jsonld("Three" + BS + "u00a0federal comment letters on file.")))
    mm, hits = scan(clc, site)
    assert mm == [], "a correct escaped count was flagged: %r" % mm
    assert letters_values(hits) == [3], "the escaped count was not read as 3: %r" % hits


def arm_escaped_newline_and_tab_read_as_whitespace(clc, tmp):
    """The control escapes (n, t) and a backslash-u000a read as whitespace, as the decoded string has it."""
    for name, desc in (("esc_n", "ten" + BS + "nletters filed"), ("esc_t", "ten" + BS + "tletters filed"),
                       ("esc_u000a", "ten" + BS + "u000aletters filed")):
        site = make_site(tmp, name, page(jsonld(desc)))
        mm, _ = scan(clc, site)
        assert letters_values(mm) == [10], "%s: not flagged: %r" % (name, mm)


def arm_single_line_minified_block(clc, tmp):
    """A whole JSON-LD block on one line, beside other markup, is decoded on its own span only."""
    line = ('<meta name="x" content="a' + BS + 'u00a0b"><script type="application/ld+json">{"description": "ten' + BS +
            'u00a0letters filed"}</script><script type="application/ld+json">{"name": "four' + BS +
            'u00a0letters filed"}</script>')
    site = make_site(tmp, "minified", page([line]))
    mm, _ = scan(clc, site)
    assert letters_values(mm) == [4, 10], "both blocks on one line not read: %r" % mm
    assert all(m["line"] == line_of(site, "four") for m in mm), "wrong line: %r" % mm


def arm_type_attribute_variants(clc, tmp):
    """Single quotes, a bare value and any letter case all name a JSON-LD block."""
    for name, attr in (("single", "type='application/ld+json'"), ("bare", "type=application/ld+json"),
                       ("upper", 'TYPE="Application/LD+JSON"')):
        site = make_site(tmp, "type_" + name, page(jsonld("ten" + BS + "u00a0letters filed", attr)))
        mm, _ = scan(clc, site)
        assert letters_values(mm) == [10], "%s: block not decoded: %r" % (name, mm)


def arm_decoding_is_jsonld_only(clc, tmp):
    """The same escape outside JSON-LD (visible text, a non-JSON-LD script) is raw text, read as before."""
    body = ("<p>ten" + BS + "u00a0letters filed</p>\n<script>var s = 'ten" + BS + "u00a0letters filed';</script>\n"
            '<script type="application/json">{"d": "ten' + BS + 'u00a0letters filed"}</script>')
    site = make_site(tmp, "outside", page(body=body))
    mm, hits = scan(clc, site)
    assert mm == [] and letters_values(hits) == [], "an escape outside JSON-LD was decoded: %r %r" % (mm, hits)


def arm_escaped_backslash_stays_literal(clc, tmp):
    """An escaped backslash then u00a0 is the literal text backslash-u00a0, not a space: decoding runs left to right."""
    site = make_site(tmp, "dbl", page(jsonld("ten" + BS + BS + "u00a0letters filed")))
    mm, _ = scan(clc, site)
    assert mm == [], "an escaped backslash was decoded as an escape: %r" % mm


def arm_lone_surrogate_does_not_break_the_scan(clc, tmp):
    """A lone surrogate escape reads as U+FFFD and the scan goes on to read the count beside it."""
    site = make_site(tmp, "surrogate", page(jsonld("x" + BS + "ud800 ten" + BS + "u00a0letters filed")))
    mm, _ = scan(clc, site)
    assert letters_values(mm) == [10], "scan did not read past a lone surrogate: %r" % mm


def arm_count_guard_ignore_still_exempts(clc, tmp):
    """The documented exception marker on the source line still exempts a decoded JSON-LD count."""
    lines = ["<script type=\"application/ld+json\">",
             '{"description": "ten' + BS + 'u00a0letters filed"}  <!-- count-guard-ignore -->', "</script>"]
    site = make_site(tmp, "ignore", page(lines))
    mm, _ = scan(clc, site)
    assert mm == [], "count-guard-ignore did not exempt the decoded count: %r" % mm


def arm_decoder_table(clc, tmp):
    """The decoder itself, escape by escape: what each JSON escape stands for, read left to right."""
    table = [
        ("ten" + BS + "u00a0letters", "ten\u00a0letters"),       # a no-break space, the realistic escaped count
        ("a" + BS + BS + "u00a0b", "a" + BS + "u00a0b"),         # an escaped backslash: the u00a0 after it is text
        (BS + BS + BS + BS, BS + BS),                            # two escaped backslashes are two backslashes
        (BS + "u0041" + BS + '"' + BS + "/", 'A"/'),             # a letter, a quote and a slash
        ("a" + BS + "nb" + BS + "tc" + BS + "u0009d", "a b c d"),  # control escapes and a control character
        ("x" + BS + "ud800y", "x\ufffdy"),                       # a lone surrogate
        ("no escape here", "no escape here"),
    ]
    for raw, want in table:
        got = clc.decode_json_escapes(raw)
        assert got == want, "decode_json_escapes(%r) = %r, expected %r" % (raw, got, want)


def arm_unescaped_pages_read_unchanged(clc, tmp):
    """A page with no escape in its JSON-LD decodes to nothing, so the scan reads exactly its raw lines."""
    lines = page(jsonld("Three federal comment letters.")).splitlines(True)
    assert clc.jsonld_decoded_lines(lines) == {}, "a page with no escape was rewritten"


def arm_cli_exit_codes_and_note(clc, tmp):
    """Run as the deploy gate runs it: exit 1 and the JSON-LD note on an escaped wrong count, exit 0 when right."""
    for name, desc, want_rc in (("cli_wrong", "ten" + BS + "u00a0letters filed", 1),
                                ("cli_right", "Three" + BS + "u00a0federal comment letters", 0)):
        site = make_site(tmp, name, page(jsonld(desc)))
        shutil.copy(str(TOOL), str(site / "scripts" / "check_letter_count.py"))
        r = subprocess.run([sys.executable, "scripts/check_letter_count.py"], cwd=str(site), capture_output=True,
                           text=True, timeout=120)
        out = r.stdout + r.stderr
        assert r.returncode == want_rc, "%s: rc %d, expected %d: %s" % (name, r.returncode, want_rc, out[-600:])
        if want_rc == 1:
            assert "read in JSON-LD with its JSON escapes decoded" in out, "%s: no JSON-LD note: %s" % (name, out)


def run_cli(site, *flags):
    shutil.copy(str(TOOL), str(site / "scripts" / "check_letter_count.py"))
    # The script's own folder comes first on its path, so the fixture's scripts/pypdf.py stands in for the real package.
    r = subprocess.run([sys.executable, "scripts/check_letter_count.py", *flags], cwd=str(site), capture_output=True,
                       text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr


def make_docx(path, text):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", "<w:document><w:t>" + text + "</w:t></w:document>")


def arm_resume_bullet_is_read_whatever_follows_letters(clc, tmp):
    """A resume that says 3 in its strip and 2 in its Experience bullet fails on the bullet, whatever words follow it."""
    for name, tail in (("agencies", " to federal agencies"), ("program", " across a federal regulatory program"),
                       ("reworded", " on stablecoin rules")):
        site = make_site(tmp, "resume_" + name, page())
        (site / "resumes").mkdir()
        make_docx(site / "resumes" / "Zukowski_Resume_X.docx",
                  "3 federal comment letters. Contributed 2 comment letters" + tail + ".")
        mm, _, _ = clc.scan_detailed(str(site), clc.derive_program_stats(str(site)))
        got = [m["found"] for m in mm if m["kind"] == "resume_docx_letters"]
        assert got == [2], "%s: expected the bullet's 2 alone, got %r" % (name, got)


def arm_pdf_left_out_without_pypdf_is_named(clc, tmp):
    """With pypdf not importable the run still passes, and names each PDF it left out, with --quiet too."""
    site = make_site(tmp, "nopypdf", page())
    (site / "resumes").mkdir()
    (site / "resumes" / "Zukowski_Resume_X.pdf").write_bytes(b"%PDF-1.4")
    (site / "letters" / "all-letters.pdf").write_bytes(b"%PDF-1.4")
    (site / "scripts" / "pypdf.py").write_text("raise ImportError('no pypdf in this fixture')\n", encoding="utf-8")
    for flags in ((), ("--quiet",)):
        rc, out = run_cli(site, *flags)
        assert "NOT READ" in out and "resumes/Zukowski_Resume_X.pdf" in out and "letters/all-letters.pdf" in out, out[-600:]
        assert "2 PDF surface(s)" in out, out[-600:]
        assert "could not be read" not in out, out[-600:]
        assert rc == 0, "rc %d: %s" % (rc, out[-600:])


def arm_unreadable_pdf_fails(clc, tmp):
    """With pypdf present, a PDF that cannot be parsed fails the check and is named, never passed over."""
    site = make_site(tmp, "badpdf", page())
    (site / "letters" / "all-letters.pdf").write_bytes(b"not a pdf")
    (site / "scripts" / "pypdf.py").write_text("def PdfReader(path):\n    raise ValueError('broken file')\n", encoding="utf-8")
    rc, out = run_cli(site, "--quiet")
    assert rc == 1 and "letters/all-letters.pdf: ValueError: broken file" in out, "rc %d: %s" % (rc, out[-600:])


ARMS = [v for k, v in sorted(globals().items()) if k.startswith("arm_")]


def main():
    try:
        clc = load_tool()
    except BaseException:                          # a subject that cannot load fails every arm, never passes them
        traceback.print_exc()
        print("FAIL: could not load %s" % TOOL)
        return 1
    failed = 0
    tmp = tempfile.mkdtemp(prefix="clc_jsonld_")
    try:
        for arm in ARMS:
            try:
                arm(clc, tmp)
                print("PASS %s" % arm.__name__)
            except BaseException as e:             # SystemExit from a subject counts as a failure of its arm
                failed += 1
                print("FAIL %s: %s: %s" % (arm.__name__, type(e).__name__, e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d of %d arm(s) passed against %s" % (len(ARMS) - failed, len(ARMS), TOOL))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
