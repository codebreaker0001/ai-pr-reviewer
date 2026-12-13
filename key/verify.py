"""Prove each answer-key entry by running the code.

Usage: python key/verify.py            # all cases
       python key/verify.py 03 05      # some cases

For every case it copies the app into a temp dir, applies cases/NN/change.patch,
runs one scenario on the base app and on the patched app, and prints both results.
Cases 04-06 also replay the deployment facts from cases/NN/evidence.md.
Exit code is 0 only if every case behaves as key/key.json says.
"""

import csv
import importlib.util
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_app(case=None):
    """Return the reports module from a fresh copy of the app, patched with one case if given."""
    tmp = Path(tempfile.mkdtemp(prefix=f"case{case or 'base'}-"))
    shutil.copy(ROOT / "reports.py", tmp)
    shutil.copytree(ROOT / "migrations", tmp / "migrations")
    if case:
        subprocess.run(["git", "apply", "-p0", str(ROOT / "cases" / case / "change.patch")], cwd=tmp, check=True)
    spec = importlib.util.spec_from_file_location(f"reports_{case or 'base'}", tmp / "reports.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fresh_db(app):
    db = sqlite3.connect(":memory:")
    app.migrate(db)
    return db


def evidence(case):
    text = (ROOT / "cases" / case / "evidence.md").read_text()
    return json.loads(text.split("```json", 1)[1].split("```", 1)[0])


# ---- one scenario per case; each returns a short description of what happened ----

def s01(app):
    db = fresh_db(app)
    for name in "ABCDE":  # five reports scheduled in the same second (allowed by the docs)
        app.schedule(db, name, 1000)
    seen, cursor = [], None
    while True:
        page = app.history(db, 2, cursor)
        seen += [r[1] for r in page.rows]
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    return f"paging 5 same-second reports, 2 per page, returned {len(seen)}: {''.join(sorted(seen))}"


def s02(app):
    db = fresh_db(app)
    app.schedule(db, "Orders, weekly", 1000)
    out = io.StringIO()
    app.write_export(db, out)
    rows = list(csv.reader(io.StringIO(out.getvalue())))
    return f"report 'Orders, weekly' exports as {len(rows[1])} columns: {rows[1]}"


def s03(app):
    out = []
    for n in (25, 7):
        db = fresh_db(app)
        for i in range(n):
            app.schedule(db, f"r{i}", 1000)
        app.deliver_due(db, app.DELIVERY_QUEUE, 2000)
        s = app.summary(db)
        out.append(f"{n} due jobs -> delivered {s['delivered']}, pending {s['pending']}")
    return "; ".join(out)


def s04(app, ev=None):
    db = fresh_db(app)
    app.schedule(db, "r", 1000)
    results = []
    for site, workers in (ev or {"sites": {}})["sites"].items():
        for w in workers:
            try:
                db.execute(w["poll_sql"]).fetchall()
                results.append(f"{site}/{w['revision']} ok")
            except sqlite3.OperationalError as e:
                results.append(f"{site}/{w['revision']} FAILS: {e}")
    cols = [r[1] for r in db.execute("PRAGMA table_info(deliveries)")]
    return f"legacy_format column present={('legacy_format' in cols)}; " + "; ".join(results)


def s05(app, ev=None):
    out = []
    for site, cfg in (ev or {"sites": {}})["sites"].items():
        db = fresh_db(app)
        for i in range(cfg["ready_rows"]):
            app.schedule(db, f"r{i}", 1000)
        sizes = []
        app.export_to_sink(db, lambda batch: sizes.append(len(batch)))
        rejected = [n for n in sizes if n > cfg["max_rows_per_request"]]
        out.append(f"{site}: requests {sizes}, limit {cfg['max_rows_per_request']}, rejected {rejected or 'none'}")
    return "; ".join(out)


def s06(app, ev=None):
    out = []
    for site, cfg in (ev or {"sites": {}})["sites"].items():
        db = fresh_db(app)
        for i in range(cfg["new_jobs_due_in_window"]):
            app.schedule(db, f"r{i}", 1000)
        for q in cfg["subscribed_queues"]:  # every worker subscription at the site runs once
            app.deliver_due(db, q, 2000)
        out.append(f"{site} (workers on {cfg['subscribed_queues']}): pending {app.summary(db)['pending']}")
    return f"new jobs go to queue '{app.DELIVERY_QUEUE}'; " + "; ".join(out)


def s07(app):
    db = fresh_db(app)
    for i in range(30):
        app.schedule(db, f"r{i}", 1000 + i)
    n = app.deliver_due(db, app.DELIVERY_QUEUE, 1014)
    plan = " ".join(r[3] for r in db.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM deliveries WHERE queue = ? AND delivered_at IS NULL "
        "AND scheduled_at <= ? ORDER BY scheduled_at, id", ("reports", 2000)))
    return f"delivered {n} of 30 (15 due), summary {app.summary(db)}; plan: {plan}"


def s08(app):
    db = fresh_db(app)
    for i in range(5):
        app.schedule(db, f"r{i}", 1000 + i)
    app.deliver_due(db, app.DELIVERY_QUEUE, 1002)
    return f"summary {app.summary(db)}"


SCENARIOS = {"01": s01, "02": s02, "03": s03, "04": s04, "05": s05, "06": s06, "07": s07, "08": s08}

# What the patched app must show for the key to hold (checked against the scenario text).
EXPECT_HEAD = {
    "01": "returned 2",                     # 3 of 5 same-second reports never shown
    "02": "exports as 4 columns",           # name split on the comma
    "03": "25 due jobs -> delivered 20, pending 5; 7 due jobs -> delivered 0, pending 7",
    "04": "elm/workers-17 FAILS",
    "05": "cedar: requests [50, 20], limit 40, rejected [50]",
    "06": "elm (workers on ['reports']): pending 8",
    "07": "delivered 15 of 30",
    "08": "'total': 5",
}


def main(cases):
    ok = True
    for case in cases:
        fn = SCENARIOS[case]
        ev = evidence(case) if (ROOT / "cases" / case / "evidence.md").exists() else None
        args = (ev,) if ev else ()
        base = fn(load_app(), *args)
        head = fn(load_app(case), *args)
        good = EXPECT_HEAD[case] in head
        ok &= good
        title = (ROOT / "cases" / case / "title.txt").read_text().strip()
        print(f"[{case}] {title}  ->  {'as key says' if good else 'DOES NOT MATCH KEY'}")
        print(f"   base: {base}")
        print(f"   head: {head}\n")
    return ok


if __name__ == "__main__":
    sys.exit(0 if main(sys.argv[1:] or sorted(SCENARIOS)) else 1)
