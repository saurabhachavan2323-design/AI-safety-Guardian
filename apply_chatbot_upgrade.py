"""Lets GUARDIAN answer general questions. Run once from the folder with app.py:
    python apply_chatbot_upgrade.py
Backup: guardian_bot.py.before-upgrade. Nothing is written unless every edit applies.
Put your own facts (site rules, how-tos) in guardian_knowledge.txt."""
import ast
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BOT = ROOT / "guardian_bot.py"
MARK = "# --- general assistant upgrade ---"


def once(t, old, new, label):
    if t.count(old) != 1:
        sys.exit(f"Could not patch ({label}). Nothing was changed.")
    return t.replace(old, new, 1)


PROMPT = '''        ''' + MARK + '''
        kb_path = BASE_DIR / "guardian_knowledge.txt"
        knowledge = kb_path.read_text(encoding="utf-8")[:20000] if kb_path.exists() else ""
        system_prompt = (
            "You are GUARDIAN, the assistant inside 'AI Safety Guardian', an industrial safety platform.\\n"
            "Answer any question the user asks, on any subject (general knowledge, study, coding, writing, "
            "maths, daily life), not only safety. Reply in the user's language. Be direct and clear; "
            "do not introduce yourself. If you are not sure, say so.\\n"
            "Decline only requests that could seriously harm people.\\n"
            "For this plant's counts, cameras, incidents and workers use ONLY LIVE_SYSTEM_JSON and never invent "
            "values. Share worker records only if workers.authorized is true. "
            "For an emergency happening now, tell the user to raise the alarm and follow the site procedure first.\\n\\n"
            f"SITE_KNOWLEDGE:\\n{knowledge}\\n"
            f"REALTIME_CLOCK: {json.dumps(clock)}\\n"
            f"REALTIME_WEATHER: {json.dumps(weather)}\\n"
            f"LIVE_SYSTEM_JSON: {json.dumps(snapshot, default=str)}"
        )

'''

CALL = '''try:
                        from google.genai import types
                        cfg = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())])
                        resp = client.models.generate_content(model=model, contents=full_prompt, config=cfg)
                    except Exception as exc:
                        print("GUARDIAN: web search failed, retrying without it:", exc)
                        resp = client.models.generate_content(model=model, contents=full_prompt)'''


def main():
    if not BOT.exists():
        sys.exit("guardian_bot.py not found here.")
    t = BOT.read_text(encoding="utf-8")
    if MARK in t:
        print("Already applied.")
        return
    t = once(t, "import os\n", "import os\nimport re\n", "import")
    t = once(t, '"gemini-2.5-flash"', '"gemini-3.8-flash"', "model")
    a, b = t.find("        system_prompt = (\n"), t.find("        if reply is None:\n")
    if not 0 <= a < b:
        sys.exit("Could not patch (prompt). Nothing was changed.")
    t = t[:a] + PROMPT + t[b:]
    t = once(t, "resp = client.models.generate_content(model=model, contents=full_prompt)", CALL, "model call")
    t = once(t, "                except Exception:\n                    reply = None\n",
             '                except Exception as exc:\n                    print("GUARDIAN: Gemini call failed:", exc)\n                    reply = None\n', "error log")
    # informational questions ("what causes a gas leak") go to the AI, not the fixed emergency text
    t = once(t, 'if any(k in q_low for k in ("gas leak",',
             'asking_why = q_low.startswith(("what causes", "why do", "why does", "how does", "history of"))\n'
             '        if not asking_why and any(k in q_low for k in ("gas leak",', "gas rule")
    t = once(t, 'elif any(k in q_low for k in ("fire emergency",',
             'elif not asking_why and any(k in q_low for k in ("fire emergency",', "fire rule")
    t = once(t, 'if "time" in q or "date" in q:',
             'if intent != "Worker Information" and re.search(r"\\b(time|date)\\b", q):', "time match")
    t = once(t, "f\"I'm **GUARDIAN**, your AI Safety Guardian assistant for **{snapshot['organization']}**.\\n\"",
             'f"The AI service is unavailable, so I can only report on this system right now.\\n"', "offline text")
    ast.parse(t)
    shutil.copy2(BOT, BOT.with_name(BOT.name + ".before-upgrade"))
    BOT.write_text(t, encoding="utf-8")
    req = ROOT / "requirements_extra.txt"
    if req.exists() and "google-genai" not in req.read_text(encoding="utf-8"):
        req.write_text(req.read_text(encoding="utf-8").rstrip() + "\ngoogle-genai\n", encoding="utf-8")
    print("Done. Now run: pip install -U google-genai   then restart the app.")


if __name__ == "__main__":
    main()
