"""Re-run the checks behind the NOVEL labels in grading/claims.csv.

Setup (Git Bash): for c in 01 02 04 07; do mkdir -p DIR/$c && git archive refs/upstream/pilot/$c | tar -x -C DIR/$c; done
                 mkdir -p DIR/02base && git archive refs/upstream/pilot/base | tar -x -C DIR/02base
Run:   python grading/novel_checks.py DIR
"""
import sqlite3, sys, os, io, threading, time, importlib.util, pathlib, tempfile
root = pathlib.Path(sys.argv[1])
def load(case):
    spec = importlib.util.spec_from_file_location(f"r{case}", root/case/"reports.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

# 01: does history still use an index?
r = load("01"); db = sqlite3.connect(":memory:"); r.migrate(db)
print("01 plan head:", [x[-1] for x in db.execute("EXPLAIN QUERY PLAN SELECT id, report, scheduled_at FROM deliveries WHERE scheduled_at < ? ORDER BY scheduled_at DESC, id DESC LIMIT ?", (5, 3))])
print("01 plan base:", [x[-1] for x in db.execute("EXPLAIN QUERY PLAN SELECT id, report, scheduled_at FROM deliveries WHERE id < ? ORDER BY id DESC LIMIT ?", (5, 3))])

# 04 / 07: two processes that both read user_version=1 before either migrates
def race(case):
    d = tempfile.mkdtemp(); path = os.path.join(d, "x.sqlite")
    base = sqlite3.connect(path); m = load(case)
    base.executescript((root/case/"migrations"/"001_initial.sql").read_text() + "\nPRAGMA user_version = 1;"); base.close()
    a, b = sqlite3.connect(path), sqlite3.connect(path)
    va = a.execute("PRAGMA user_version").fetchone()[0]; vb = b.execute("PRAGMA user_version").fetchone()[0]
    mig = sorted((root/case/"migrations").glob("002_*.sql"))[0]
    def run(db, v):
        if 2 > v:
            with db: db.executescript(f"BEGIN;\n{mig.read_text()}\nPRAGMA user_version = 2;\nCOMMIT;")
    run(a, va)
    try: run(b, vb); print(case, "second migrate: OK")
    except Exception as e: print(case, "second migrate FAILS:", type(e).__name__, e)
race("04"); race("07")

# 02: does a stalled streaming export block a writer?
def lock_test(case, stall):
    d = tempfile.mkdtemp(); path = os.path.join(d, "x.sqlite"); m = load(case)
    db = sqlite3.connect(path); m.migrate(db)
    for i in range(5): m.schedule(db, f"r{i}", i)
    class Slow(io.StringIO):
        def write(self, s):
            if s.startswith("1,") or s.startswith("1\r") : time.sleep(stall)
            return super().write(s)
    res = {}
    def writer():
        time.sleep(0.3); w = sqlite3.connect(path, timeout=0.5)
        try: m.schedule(w, "new", 99); res["w"] = "write OK"
        except Exception as e: res["w"] = f"write FAILS: {e}"
    t = threading.Thread(target=writer); t.start(); m.write_export(db, Slow()); t.join(); print(case, "export stalled", stall, "s ->", res["w"])
lock_test("02", 1.5); lock_test("02base", 1.5)

# 01: a cursor issued by base (a delivery id) read by head as a scheduled_at cutoff (02base holds the pinned base app)
b, h = load("02base"), load("01"); db = sqlite3.connect(":memory:"); b.migrate(db)
for i in range(5): b.schedule(db, f"r{i}", 1_700_000_000 + i)
old = b.history(db, 2).next_cursor
print("01 base cursor", old, "-> head next page:", h.history(db, 2, old).rows, "| base next page:", b.history(db, 2, old).rows)
