"""GUARDIAN knowledge base: approved questions and answers the chatbot learns from.

Two kinds of entries live in the table guardian_knowledge:
  * seed entries (organization_id = 0) come from guardian_knowledge_seed.json and are shared by every company;
  * taught entries belong to one company and are added on the Teach Guardian page. They win over seed entries.

search() finds the entries closest to a question with plain word matching (no internet, no model).
"""
import json
import math
import re
from pathlib import Path

SEED_FILE = Path(__file__).resolve().parent / "guardian_knowledge_seed.json"
STRONG = 0.80   # close enough to answer with the stored answer as it is
USABLE = 0.45   # relevant enough to give to Gemini as background (or to answer offline)
MAX_Q, MAX_A = 300, 4000

STOP = set("""a an the is are was were be been am do does did can could should would will shall may might must i me my we our us you your
it its this that these those of to in on at for from by with about as and or but if so than then there here what whats which who whom
how when where why please tell show give explain describe need want know get use using any some more also just very really able like
hi hello hey guardian bot""".split())

SYN = {
    "hat": "helmet", "hardhat": "helmet", "jacket": "vest", "hivis": "vest", "respirator": "mask", "breathing": "mask",
    "goggle": "eye", "goggles": "eye", "glove": "gloves", "leakage": "leak", "leaks": "leak", "leaking": "leak",
    "detection": "detect", "detecting": "detect", "detected": "detect", "disconnected": "offline", "disconnect": "offline",
    "connection": "connect", "connected": "connect", "connecting": "connect", "slowly": "slow", "lag": "slow", "laggy": "slow",
    "lagging": "slow", "fps": "slow", "freezing": "slow", "reports": "report", "incidents": "incident", "cameras": "camera",
    "workers": "worker", "employees": "worker", "employee": "worker", "staff": "worker", "zones": "zone", "alarms": "alarm",
    "siren": "alarm", "sirens": "alarm", "beep": "alarm", "buzzer": "alarm", "sounds": "sound", "audio": "sound",
    "phone": "mobile", "android": "mobile", "iphone": "mobile", "webcam": "camera", "cctv": "camera", "ipcam": "camera",
    "signin": "login", "password": "login", "username": "login", "pdf": "print", "printing": "print", "csv": "export",
    "download": "export", "spillage": "spill", "spills": "spill", "chemicals": "chemical", "acid": "chemical",
    "evacuate": "evacuation", "evacuating": "evacuation", "exit": "evacuation", "fires": "fire", "extinguisher": "fire",
    "helmets": "helmet", "vests": "vest", "masks": "mask", "db": "database", "sqlite": "database", "faq": "help",
    "checkin": "check", "checkout": "check", "badges": "badge", "qr": "badge", "illness": "medical", "sick": "medical",
    "disease": "medical", "health": "medical", "medication": "medical", "plant": "factory", "mistake": "false", "wrong": "false",
}


def _stem(w):
    if len(w) > 4:
        for suf in ("ing", "ed", "es", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                return w[: -len(suf)]
    return w


def tokens(text):
    t = (text or "").lower().replace("hard hat", "helmet").replace("hi vis", "vest").replace("check in", "checkin").replace("check out", "checkout")
    out = []
    for w in re.findall(r"[a-z0-9]+", t):
        if w in STOP:
            continue
        w = SYN.get(w, w)
        w = SYN.get(_stem(w), _stem(w))
        if w and w not in STOP:
            out.append(w)
    return out


# ----------------------------------------------------------------------------- storage
def ensure_tables(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS guardian_knowledge (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL DEFAULT 0,
            seed_key TEXT,
            category TEXT NOT NULL DEFAULT 'Website Assistant',
            question TEXT NOT NULL,
            variants TEXT NOT NULL DEFAULT '[]',
            keywords TEXT NOT NULL DEFAULT '',
            answer TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'taught',
            active INTEGER NOT NULL DEFAULT 1,
            created_by INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_guardian_kb_seed ON guardian_knowledge(seed_key)")
    _sync_seeds(conn)


_seed_sig = {}


def _sync_seeds(conn):
    """Load guardian_knowledge_seed.json into the table (again whenever the file changes)."""
    try:
        sig = SEED_FILE.stat().st_mtime_ns
    except OSError:
        return
    row = conn.execute("SELECT COUNT(*) FROM guardian_knowledge WHERE seed_key IS NOT NULL").fetchone()
    if _seed_sig.get("sig") == sig and row[0] > 0:
        return
    try:
        seeds = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    keys = set()
    for s in seeds:
        keys.add(s["key"])
        qs = [q.strip() for q in s["questions"] if q.strip()]
        conn.execute(
            """
            INSERT INTO guardian_knowledge (organization_id, seed_key, category, question, variants, keywords, answer, source, active)
            VALUES (0, ?, ?, ?, ?, ?, ?, 'seed', 1)
            ON CONFLICT(seed_key) DO UPDATE SET category=excluded.category, question=excluded.question, variants=excluded.variants,
                keywords=excluded.keywords, answer=excluded.answer, updated_at=CURRENT_TIMESTAMP
            """,
            (s["key"], s.get("category", "Website Assistant"), qs[0], json.dumps(qs[1:]), s.get("keywords", ""), s["answer"]),
        )
    for (k,) in conn.execute("SELECT seed_key FROM guardian_knowledge WHERE seed_key IS NOT NULL").fetchall():
        if k not in keys:
            conn.execute("DELETE FROM guardian_knowledge WHERE seed_key = ?", (k,))
    conn.commit()
    _seed_sig["sig"] = sig


def _clean(text, limit):
    return re.sub(r"[ \t]+\n", "\n", str(text or "").strip())[:limit]


def add_entry(conn, org_id, question, answer, category="Website Assistant", keywords="", user_id=None, variants=None, source="taught"):
    question, answer = _clean(question, MAX_Q), _clean(answer, MAX_A)
    if len(question) < 3 or len(answer) < 3:
        raise ValueError("Please give both a question and an answer.")
    cur = conn.execute(
        "INSERT INTO guardian_knowledge (organization_id, category, question, variants, keywords, answer, source, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (int(org_id), category, question, json.dumps([_clean(v, MAX_Q) for v in (variants or []) if str(v).strip()][:10]),
         _clean(keywords, 300), answer, source, user_id),
    )
    return cur.lastrowid


def update_entry(conn, org_id, entry_id, **fields):
    row = conn.execute("SELECT id FROM guardian_knowledge WHERE id = ? AND organization_id = ?", (entry_id, int(org_id))).fetchone()
    if not row:
        return False
    sets, params = [], []
    for k, limit in (("question", MAX_Q), ("answer", MAX_A), ("keywords", 300), ("category", 40)):
        if k in fields and fields[k] is not None:
            v = _clean(fields[k], limit)
            if k in ("question", "answer") and len(v) < 3:
                raise ValueError("Question and answer cannot be empty.")
            sets.append(f"{k} = ?")
            params.append(v)
    if "variants" in fields and fields["variants"] is not None:
        sets.append("variants = ?")
        params.append(json.dumps([_clean(v, MAX_Q) for v in fields["variants"] if str(v).strip()][:10]))
    if "active" in fields and fields["active"] is not None:
        sets.append("active = ?")
        params.append(1 if fields["active"] else 0)
    if not sets:
        return True
    conn.execute(f"UPDATE guardian_knowledge SET {', '.join(sets)}, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND organization_id = ?", (*params, entry_id, int(org_id)))
    return True


def delete_entry(conn, org_id, entry_id):
    return conn.execute("DELETE FROM guardian_knowledge WHERE id = ? AND organization_id = ?", (entry_id, int(org_id))).rowcount > 0


def list_entries(conn, org_id):
    rows = conn.execute(
        "SELECT id, category, question, variants, keywords, answer, source, active, created_at, updated_at FROM guardian_knowledge WHERE organization_id = ? ORDER BY id DESC",
        (int(org_id),),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["variants"] = json.loads(d["variants"] or "[]")
        out.append(d)
    return out


def counts(conn, org_id):
    seeds = conn.execute("SELECT COUNT(*) FROM guardian_knowledge WHERE organization_id = 0").fetchone()[0]
    mine = conn.execute("SELECT COUNT(*) FROM guardian_knowledge WHERE organization_id = ?", (int(org_id),)).fetchone()[0]
    return {"built_in": seeds, "taught": mine}


# ----------------------------------------------------------------------------- search
def search(conn, org_id, query, k=3):
    """Best matching active entries for the question: [{id, score, question, answer, category, source}, ...]."""
    qt = tokens(query)
    if not qt:
        return []
    rows = conn.execute(
        "SELECT id, organization_id, category, question, variants, keywords, answer, source FROM guardian_knowledge "
        "WHERE active = 1 AND organization_id IN (0, ?)",
        (int(org_id),),
    ).fetchall()
    docs = []
    for r in rows:
        variants = [r["question"]] + json.loads(r["variants"] or "[]")
        vsets = [set(tokens(v)) for v in variants]
        kw = set(tokens(r["keywords"]))
        docs.append((r, vsets, kw, set(tokens(r["answer"]))))
    n = max(1, len(docs))
    df = {}
    for _, vsets, kw, _a in docs:
        for t in set().union(*vsets) | kw:
            df[t] = df.get(t, 0) + 1
    top_idf = math.log(1 + n)

    def idf(t):
        d = df.get(t)
        return math.log(1 + n / (1 + d)) if d else top_idf * 0.3  # words no entry knows say little about the match

    qset = set(qt)
    q_total = sum(idf(t) for t in qset) or 1.0
    qnorm = " ".join(qt)
    scored = []
    for r, vsets, kw, ans in docs:
        best = 0.0
        for vs in vsets:
            known = vs | kw
            hit_q = sum(idf(t) for t in qset if t in known)
            hit_a = sum(idf(t) for t in qset if t not in known and t in ans) * 0.35
            coverage = (hit_q + hit_a) / q_total
            d_total = sum(idf(t) for t in vs) or 1.0
            precision = sum(idf(t) for t in vs if t in qset) / d_total
            sc = 0.6 * coverage + 0.4 * precision
            if " ".join(sorted(vs)) == " ".join(sorted(qset)):
                sc = 1.0
            best = max(best, sc)
        if r["organization_id"] and best:
            best = min(1.0, best * 1.1)  # what the plant taught wins over the built-in answer
        if best >= 0.2:
            scored.append({"id": r["id"], "score": round(best, 3), "question": r["question"], "answer": r["answer"],
                           "category": r["category"], "source": r["source"], "org": r["organization_id"]})
    scored.sort(key=lambda x: (-x["score"], -x["org"]))
    return scored[:k]