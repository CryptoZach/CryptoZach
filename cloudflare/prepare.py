#!/usr/bin/env python3
"""prepare.py: what has to be right before the built site goes to Cloudflare. wrangler does the upload itself.

USE, in the job deploy-cloudflare of .github/workflows/build-deploy.yml
  python3 cloudflare/prepare.py files <artifact.tar> <folder>   lay out the files of the build, add _redirects and _headers, check them
  python3 cloudflare/prepare.py account                         take the account's number, or find it when the key may ask for it
  python3 cloudflare/prepare.py --selftest                      its own arms, without the network
Exit: 0 ready, 1 not ready. Then nothing is uploaded, and the site stays as it is.
"""
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ADDED = (os.path.join(os.path.dirname(HERE), "_redirects"), os.path.join(HERE, "_headers"))
NEEDED = ("index.html", "404.html", "robots.txt", "sitemap.xml", "styles.css", "script.js", "build.json")
# Cloudflare's limits for a free account, read on January 1, 2027.
MOST_FILES = 20000
MOST_BYTES = 25 * 1024 * 1024
ACCOUNTS = "https://api.cloudflare.com/client/v4/accounts?per_page=50"


class NotReady(Exception):
    pass


def lay_out(tar, folder, commit, added=ADDED):
    """Unpack the build's files and put Cloudflare's two lists beside them. Returns (files, bytes of the largest one)."""
    if os.path.exists(folder) and os.listdir(folder):
        raise NotReady("%s is not empty, so old files could go along" % folder)
    os.makedirs(folder, exist_ok=True)
    with tarfile.open(tar) as t:
        t.extractall(folder, filter="data")          # refuses a name that leads out of the folder
    for path in added:
        shutil.copyfile(path, os.path.join(folder, os.path.basename(path)))
    sizes = {}
    for d, _dirs, names in os.walk(folder):
        for n in names:
            p = os.path.join(d, n)
            sizes[os.path.relpath(p, folder)] = os.path.getsize(p)
    missing = [n for n in NEEDED if not sizes.get(n)]
    if missing:
        raise NotReady("the build holds no %s" % ", ".join(missing))
    try:
        with open(os.path.join(folder, "build.json"), encoding="utf-8") as fh:
            named = json.load(fh)["commit"]
    except (OSError, ValueError, KeyError, TypeError) as x:
        raise NotReady("build.json is unreadable: %s" % type(x).__name__)
    if named != commit:
        raise NotReady("the files are of commit %s, and this run is of %s" % (str(named)[:12], str(commit)[:12]))
    if len(sizes) > MOST_FILES:
        raise NotReady("%d files, and Cloudflare takes %d" % (len(sizes), MOST_FILES))
    large = {n: s for n, s in sizes.items() if s > MOST_BYTES}
    if large:
        raise NotReady("too large for Cloudflare: %s" % ", ".join("%s (%d MiB)" % (n, s // 2 ** 20) for n, s in sorted(large.items())))
    return len(sizes), max(sizes.values())


def account_of(body):
    """The one account in Cloudflare's answer. More than one is no answer: a guess could upload to the wrong place."""
    try:
        d = json.loads(body)
        rows = d["result"] if d.get("success") else None
    except (ValueError, KeyError, TypeError, AttributeError):
        rows = None
    ids = [r.get("id") for r in rows or [] if isinstance(r, dict)]
    if len(ids) == 1 and re.fullmatch(r"[0-9a-f]{32}", str(ids[0])):
        return ids[0]
    if len(ids) > 1:
        raise NotReady("the key opens %d accounts. Store the right number as the secret CLOUDFLARE_ACCOUNT_ID" % len(ids))
    raise NotReady("the key names no account. Store the account's number as the secret CLOUDFLARE_ACCOUNT_ID. Cloudflare shows it on the "
                   "page Workers & Pages")


def account(env, fetch):
    given = (env.get("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    if given:
        if not re.fullmatch(r"[0-9a-f]{32}", given):
            raise NotReady("the secret CLOUDFLARE_ACCOUNT_ID is no account number: 32 signs from 0 to f")
        return given
    return account_of(fetch(ACCOUNTS))


def ask(url):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["CLOUDFLARE_API_TOKEN"].strip(), "User-Agent": "site-upload"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as x:
        raise NotReady("Cloudflare refused the key (HTTP %d). It may have been copied in part, or it has ended" % x.code)
    except (urllib.error.URLError, OSError) as x:
        raise NotReady("Cloudflare did not answer: %s" % type(x).__name__)


def main(argv):
    try:
        if argv[:1] == ["files"] and len(argv) == 3:
            n, largest = lay_out(argv[1], argv[2], os.environ.get("GITHUB_SHA"))
            print("%d files are ready, the largest has %.1f MiB" % (n, largest / 2 ** 20))
        elif argv == ["account"]:
            number = account(os.environ, ask)
            print("::add-mask::" + number)
            with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as fh:
                fh.write("CLOUDFLARE_ACCOUNT_ID=%s\n" % number)
            print("the key opens one account, and the upload goes there")
        else:
            print(__doc__)
            return 1
    except (NotReady, tarfile.TarError, OSError) as x:
        print("::error::not ready for Cloudflare: %s" % x)
        return 1
    return 0


def selftest():
    fails = []

    def refused(what, part, call):
        try:
            call()
        except NotReady as x:
            if part not in str(x):
                fails.append("%s: other words: %s" % (what, x))
        else:
            fails.append("%s: it was let through" % what)
    sha, a = "a" * 40, "b" * 32
    with tempfile.TemporaryDirectory() as d:
        def packed(name, **change):
            src, tar = os.path.join(d, name), os.path.join(d, name + ".tar")
            os.makedirs(os.path.join(src, "about"))
            files = {n: "x" for n in NEEDED}
            files["about/index.html"] = "y"
            files["build.json"] = json.dumps({"commit": sha})
            files.update(change.pop("files", {}))
            for n, text in files.items():
                if text is not None:
                    with open(os.path.join(src, n), "w", encoding="utf-8") as fh:
                        fh.write(text)
            with tarfile.open(tar, "w") as t:
                t.add(src, arcname=".")
            return tar
        extra = []
        for n in ("_redirects", "_headers"):
            extra.append(os.path.join(d, n))
            with open(extra[-1], "w", encoding="utf-8") as fh:
                fh.write("# " + n)
        good = packed("good")
        n, _ = lay_out(good, os.path.join(d, "out"), sha, extra)
        if n != len(NEEDED) + 3 or not os.path.isfile(os.path.join(d, "out", "_headers")):
            fails.append("the good build: %d files" % n)
        refused("a folder with old files", "not empty", lambda: lay_out(good, os.path.join(d, "out"), sha, extra))
        refused("another commit", "this run is of", lambda: lay_out(good, os.path.join(d, "o2"), "c" * 40, extra))
        refused("no start page", "index.html", lambda: lay_out(packed("t3", files={"index.html": None}), os.path.join(d, "o3"), sha, extra))
        refused("an empty page", "404.html", lambda: lay_out(packed("t4", files={"404.html": ""}), os.path.join(d, "o4"), sha, extra))
        refused("a spoiled stamp", "unreadable", lambda: lay_out(packed("t5", files={"build.json": "[1]"}), os.path.join(d, "o5"), sha, extra))
        with tarfile.open(os.path.join(d, "t6.tar"), "w") as t:
            t.add(extra[0], arcname="../outside")
        try:
            lay_out(os.path.join(d, "t6.tar"), os.path.join(d, "o6"), sha, extra)
            fails.append("a name that leads out of the folder was let through")
        except (tarfile.TarError, NotReady):
            pass
        if os.path.exists(os.path.join(d, "outside")):
            fails.append("a file was written outside of the folder")
        big = os.path.join(d, "big")
        os.makedirs(big)
        with open(os.path.join(big, "film.mp4"), "wb") as fh:
            fh.truncate(MOST_BYTES + 1)
        with tarfile.open(os.path.join(d, "t7.tar"), "w") as t:
            t.add(os.path.join(d, "good"), arcname=".")
            t.add(os.path.join(big, "film.mp4"), arcname="film.mp4")
        refused("a file over the limit", "film.mp4", lambda: lay_out(os.path.join(d, "t7.tar"), os.path.join(d, "o7"), sha, extra))

    def answer(*ids, ok=True):
        return lambda url: json.dumps({"success": ok, "result": [{"id": i} for i in ids]}).encode()
    if account({}, answer(a)) != a or account({"CLOUDFLARE_ACCOUNT_ID": " %s\n" % a}, None) != a:
        fails.append("the one account was not taken")
    refused("two accounts", "2 accounts", lambda: account({}, answer(a, "c" * 32)))
    refused("no account", "names no account", lambda: account({}, answer()))
    refused("a refusal in the answer", "names no account", lambda: account({}, answer(a, ok=False)))
    refused("no list", "names no account", lambda: account({}, lambda url: b"<html>"))
    refused("a wrong number", "32 signs", lambda: account({"CLOUDFLARE_ACCOUNT_ID": "12"}, None))
    if fails:
        print("prepare selftest: %d of its arms failed\n  %s" % (len(fails), "\n  ".join(fails)))
        return 1
    print("prepare selftest: every arm holds")
    return 0


if __name__ == "__main__":
    sys.exit(selftest() if sys.argv[1:] == ["--selftest"] else main(sys.argv[1:]))
