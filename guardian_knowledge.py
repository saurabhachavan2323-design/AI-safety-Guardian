import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import guardian_knowledge as kb


def db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    kb._seed_sig["sig"] = None
    kb.ensure_tables(c)
    return c


def test_seed_file_is_valid():
    data = json.loads(Path(kb.SEED_FILE).read_text(encoding="utf-8"))
    assert len(data) >= 50
    for e in data:
        assert e["questions"] and e["answer"] and "###" not in e["answer"]


def test_paraphrases_find_right_entry():
    c = db()
    for q, word in [("what to do if there is a gas leak", "gas"), ("why wear a helmet", "helmet"), ("camera is offline", "camera")]:
        top = kb.search(c, 1, q)[0]
        assert word in (top["question"] + top["answer"]).lower()


def test_gibberish_has_no_strong_match():
    c = db()
    r = kb.search(c, 1, "xyzzy blorple")
    assert not r or r[0]["score"] < kb.USABLE


def test_org_entry_wins_and_is_private():
    c = db()
    kb.add_entry(c, 1, "Where is the assembly point?", "North car park.")
    top = kb.search(c, 1, "Where is the assembly point?")[0]
    assert top["org"] == 1 and top["score"] >= kb.STRONG
    assert all(m["org"] != 1 for m in kb.search(c, 2, "Where is the assembly point?"))


def test_seeds_read_only_and_validation():
    c = db()
    sid = c.execute("SELECT id FROM guardian_knowledge WHERE organization_id=0 LIMIT 1").fetchone()[0]
    assert kb.delete_entry(c, 1, sid) is False
    assert kb.update_entry(c, 1, sid, answer="x" * 5) is False
    try:
        kb.add_entry(c, 1, "a", "b")
        assert False
    except ValueError:
        pass