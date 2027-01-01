#!/usr/bin/env python3
"""write_build_note.py: write down what this run of the build did, inside the repository itself.

WHY. Whoever pushed wants to know whether the push is live, and which step stopped it when it is not. GitHub's list of
runs says so, but only to a reader with a sign-in once a repository is private. So the last job of
.github/workflows/build-deploy.yml runs this program, after a failed build too. It keeps the last 60 runs in one file,
runs.json, in one commit at refs/notes/build-status. That reference is no branch and no tag: it starts no build, and no
page is made of it. Everyone who may read the repository reads it with git:

  git fetch origin +refs/notes/build-status:refs/notes/build-status && git show refs/notes/build-status:runs.json

A record has the field names of GitHub's own list (id, head_sha, status, conclusion, run_number, jobs and so on). A run
that stopped also carries the last lines of the job that stopped, so a repair needs no sign-in.

HOW A RUN IS GRADED. A job that failed or ran out of time makes it "failure". A job that was cancelled makes it
"cancelled". Without one of the two it is "success". A job that had no reason to run ("skipped") counts for neither.

USE
  python3 scripts/write_build_note.py              in the workflow, with GITHUB_TOKEN, GITHUB_REPOSITORY and GITHUB_RUN_ID
  python3 scripts/write_build_note.py --selftest   its own arms, in throwaway repositories and without the network
Exit: 0 written, 1 not written. The workflow goes on either way.
"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

REF = "refs/notes/build-status"
FILE = "runs.json"
KEEP = 60
TAIL_LINES = 80
TAIL_CHARS = 6000
OWN_JOB = "note"                                    # this job's own name in the workflow: it cannot grade itself
STOPPED = ("failure", "timed_out", "startup_failure", "action_required")
NAME = "github-actions[bot]"
MAIL = "41898282+github-actions[bot]@users.noreply.github.com"
_STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ?")
_COLOUR = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class _NoTokenOnward(urllib.request.HTTPRedirectHandler):
    """A job's log lies at another host, which refuses a request that still carries GitHub's token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            new.headers = {k: v for k, v in new.headers.items() if k.lower() != "authorization"}
        return new


def asker(token, api):
    opener = urllib.request.build_opener(_NoTokenOnward)

    def ask(path, method="GET"):
        req = urllib.request.Request(api + path, method=method, headers={"Authorization": "Bearer " + token, "User-Agent": "site-build-note",
                                                                         "Accept": "application/vnd.github+json"})
        with opener.open(req, timeout=120) as r:
            return r.read()
    return ask


def grade(jobs):
    ends = [j.get("conclusion") for j in jobs]
    if any(e in STOPPED for e in ends):
        return "failure"
    return "cancelled" if "cancelled" in ends else "success"


def slim_job(j):
    """A job with the steps that did not simply pass. Those that passed would only fill the note."""
    steps = [{"name": s.get("name"), "conclusion": s.get("conclusion")} for s in j.get("steps") or []
             if s.get("conclusion") not in ("success", "skipped")]
    return {"name": j.get("name"), "status": j.get("status"), "conclusion": j.get("conclusion"),
            "started_at": j.get("started_at"), "completed_at": j.get("completed_at"), "steps": steps}


def tail(log):
    """The last lines of a job's log, without the time stamps, the colours and GitHub's own closing lines."""
    lines = [_COLOUR.sub("", _STAMP.sub("", ln)).rstrip() for ln in log.replace("\r", "").split("\n")]
    while lines and (not lines[-1] or lines[-1].startswith(("Cleaning up orphan processes", "Post job cleanup"))):
        lines.pop()
    return "\n".join(lines[-TAIL_LINES:])[-TAIL_CHARS:]


def record(ask, repo, run_id, now):
    run = json.loads(ask("/repos/%s/actions/runs/%s" % (repo, run_id)))
    attempt = run.get("run_attempt") or 1
    jobs = json.loads(ask("/repos/%s/actions/runs/%s/attempts/%s/jobs?per_page=50" % (repo, run_id, attempt)))["jobs"]
    jobs = [j for j in jobs if j.get("name") != OWN_JOB]
    out = {k: run.get(k) for k in ("id", "name", "head_sha", "head_branch", "event", "run_number", "run_attempt", "created_at", "html_url",
                                   "display_title")}
    out.update(status="completed", conclusion=grade(jobs), updated_at=now, jobs=[slim_job(j) for j in jobs])
    if out["conclusion"] != "success":
        bad = next((j for j in jobs if j.get("conclusion") in STOPPED + ("cancelled",)), None)
        if bad is not None:
            try:
                out["log_tail"] = tail(ask("/repos/%s/actions/jobs/%s/logs" % (repo, bad["id"])).decode("utf-8", "replace"))
            except (urllib.error.URLError, OSError, KeyError) as x:
                out["log_tail"] = "(the log of this job could not be read: %s)" % type(x).__name__
    return out


def merged(old, new):
    """The list with the new record. A run that was started again has one record, its newest."""
    rows = [r for r in old if isinstance(r, dict) and r.get("id") != new.get("id")] + [new]
    rows.sort(key=lambda r: (r.get("run_number") or 0, r.get("run_attempt") or 0), reverse=True)
    return rows[:KEEP]


def git(*args, stdin=None, check=True, cwd=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME=NAME, GIT_AUTHOR_EMAIL=MAIL, GIT_COMMITTER_NAME=NAME, GIT_COMMITTER_EMAIL=MAIL)
    p = subprocess.run(["git", *args], input=stdin, capture_output=True, text=True, timeout=180, env=env, cwd=cwd)
    if check and p.returncode != 0:
        raise RuntimeError("git %s ended with %d: %s" % (args[0], p.returncode, (p.stderr or "").strip()[-300:]))
    return p


def put_note(ref, name, change, message, cwd=None, tries=3):
    """Keep one small file at a reference that is no branch and no tag. `change` gets the old text, or None, and returns the new
    one. The note is one commit without a parent, so it stays small. Returns the commit."""
    last = ""
    for _ in range(tries):
        here = git("ls-remote", "origin", ref, cwd=cwd).stdout.split()
        old, tip = None, here[0] if here else ""
        if tip:
            git("fetch", "-q", "--depth=1", "--no-tags", "origin", "+%s:%s" % (ref, ref), cwd=cwd)
            old = git("show", tip + ":" + name, check=False, cwd=cwd).stdout
        blob = git("hash-object", "-w", "--stdin", stdin=change(old), cwd=cwd).stdout.strip()
        tree = git("mktree", stdin="100644 blob %s\t%s\n" % (blob, name), cwd=cwd).stdout.strip()
        commit = git("commit-tree", tree, "-m", message, cwd=cwd).stdout.strip()
        # The lease names the note that was read: two runs that write at once cannot lose each other's record.
        p = git("push", "-q", "--force-with-lease=%s:%s" % (ref, tip), "origin", "%s:%s" % (commit, ref), check=False, cwd=cwd)
        if p.returncode == 0:
            return commit
        last = (p.stderr or "").strip()[-300:]
    raise RuntimeError("the note could not be pushed in %d tries: %s" % (tries, last))


def write(new, cwd=None):
    """Put the record into the note of the builds."""
    def change(text):
        old = []
        if text is not None:
            try:
                old = json.loads(text)["runs"]
            except (ValueError, TypeError, KeyError) as x:
                print("::warning::the old build note was unreadable (%s), so a new one starts" % type(x).__name__)
        return json.dumps({"version": 1, "runs": merged(old if isinstance(old, list) else [], new)}, indent=1) + "\n"
    return put_note(REF, FILE, change, "the build's own note: run %s, %s" % (new.get("run_number"), new.get("conclusion")), cwd=cwd)


def main():
    need = ("GITHUB_TOKEN", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    missing = [k for k in need if not os.environ.get(k)]
    if missing:
        print("::warning::no build note: %s is not set" % ", ".join(missing))
        return 1
    try:
        ask = asker(os.environ["GITHUB_TOKEN"], os.environ.get("GITHUB_API_URL") or "https://api.github.com")
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec = record(ask, os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"], now)
        commit = write(rec)
    except (RuntimeError, urllib.error.URLError, OSError, ValueError, KeyError, subprocess.SubprocessError) as x:
        print("::warning::no build note: %s: %s" % (type(x).__name__, str(x)[:300]))
        return 1
    print("build note %s: run %s attempt %s is %s" % (commit[:12], rec["run_number"], rec["run_attempt"], rec["conclusion"]))
    return 0


def selftest():
    def job(name, end, steps=(), i=1):
        return {"id": i, "name": name, "status": "completed", "conclusion": end, "started_at": "a", "completed_at": "b",
                "steps": [{"name": n, "conclusion": c} for n, c in steps]}
    fails = []

    def want(what, got, right):
        if got != right:
            fails.append("%s: got %r, want %r" % (what, got, right))

    want("all passed", grade([job("build", "success"), job("deploy", "success")]), "success")
    want("one place had no reason to run", grade([job("build", "success"), job("deploy", "skipped")]), "success")
    want("a failed step", grade([job("build", "failure"), job("deploy", "skipped")]), "failure")
    want("out of time", grade([job("build", "timed_out")]), "failure")
    want("cancelled", grade([job("build", "cancelled"), job("deploy", "skipped")]), "cancelled")
    want("a failure outranks a cancel", grade([job("a", "cancelled"), job("b", "failure")]), "failure")
    want("tail", tail("\ufeff2027-01-01T08:00:00.1234567Z one\n2027-01-01T08:00:01.1Z \x1b[31mtwo\x1b[0m\r\n2027-01-01T08:00:02.1Z Cleaning up orphan processes\n"),
         "one\ntwo")
    want("tail is short", len(tail("x" * 50 + "\n" + "\n".join("y" * 200 for _ in range(500)))) <= TAIL_CHARS, True)
    req = urllib.request.Request("https://api.example.org/a", headers={"Authorization": "Bearer t", "Accept": "x"})
    new = _NoTokenOnward().redirect_request(req, None, 302, "Found", {}, "https://logs.example.org/b")
    want("no token at the other host", ("Authorization" in new.headers, new.headers.get("Accept")), (False, "x"))

    def answers(run, jobs, log="2027-01-01T08:00:00.1Z last words\n"):
        def ask(path):
            if path.endswith("/logs"):
                if log is None:
                    raise urllib.error.URLError("gone")
                return log.encode()
            return json.dumps({"jobs": jobs} if "/jobs" in path else run).encode()
        return ask
    run = {"id": 7, "name": "Build and Deploy to GitHub Pages", "head_sha": "a" * 40, "event": "push", "run_number": 3, "run_attempt": 1,
           "display_title": "t"}
    jobs = [job("build", "failure", [("Checkout", "success"), ("Tests", "failure")]), job("deploy", "skipped"), job(OWN_JOB, None)]
    rec = record(answers(run, jobs), "o/r", "7", "now")
    want("the record of a stop", (rec["conclusion"], rec["status"], rec["jobs"][0]["steps"], rec["log_tail"], len(rec["jobs"])),
         ("failure", "completed", [{"name": "Tests", "conclusion": "failure"}], "last words", 2))
    want("a log that is gone", record(answers(run, jobs, None), "o/r", "7", "now")["log_tail"], "(the log of this job could not be read: URLError)")
    want("a run that passed has no log", "log_tail" in record(answers(run, [job("build", "success")]), "o/r", "7", "now"), False)
    want("one record for a run started again", [(r["id"], r["run_attempt"]) for r in merged([{"id": 7, "run_number": 3, "run_attempt": 1}],
                                                                                         {"id": 7, "run_number": 3, "run_attempt": 2})], [(7, 2)])
    want("the last sixty", len(merged([{"id": i, "run_number": i} for i in range(80)], {"id": 99, "run_number": 99})), KEEP)

    with tempfile.TemporaryDirectory() as d:
        far, near = os.path.join(d, "far.git"), os.path.join(d, "near")
        git("init", "-q", "--bare", far)
        git("init", "-q", near)
        git("remote", "add", "origin", far, cwd=near)
        write(dict(rec, id=1, run_number=1), cwd=near)
        write(dict(rec, id=2, run_number=2), cwd=near)
        got = json.loads(git("show", REF + ":" + FILE, cwd=far).stdout)["runs"]
        want("two runs, newest first", [r["run_number"] for r in got], [2, 1])
        want("one commit without a parent", git("rev-list", "--count", REF, cwd=far).stdout.strip(), "1")
        want("no branch and no tag", git("for-each-ref", "refs/heads", "refs/tags", cwd=far).stdout, "")
        bad = git("hash-object", "-w", "--stdin", stdin="no json", cwd=far).stdout.strip()
        tree = git("mktree", stdin="100644 blob %s\t%s\n" % (bad, FILE), cwd=far).stdout.strip()
        git("update-ref", REF, git("commit-tree", tree, "-m", "x", cwd=far).stdout.strip(), cwd=far)
        write(dict(rec, id=3, run_number=3), cwd=near)
        want("a spoiled note starts anew", [r["run_number"] for r in json.loads(git("show", REF + ":" + FILE, cwd=far).stdout)["runs"]], [3])
    if fails:
        print("write_build_note selftest: %d of its arms failed" % len(fails))
        print("\n".join("  " + f for f in fails))
        return 1
    print("write_build_note selftest: every arm holds")
    return 0


if __name__ == "__main__":
    sys.exit(selftest() if "--selftest" in sys.argv[1:] else main())
