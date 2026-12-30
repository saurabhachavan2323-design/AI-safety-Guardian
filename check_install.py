"""Run from the project folder BEFORE starting the app:   python check_install.py
Confirms every updated file is in place and every package is installed."""
import importlib.util
from pathlib import Path

root = Path(__file__).resolve().parent
problems = []

def has(path, text):
    p = root / path
    return p.exists() and text in p.read_text(encoding="utf-8", errors="ignore")

files = [
    ("app.py", "import siren"), ("attendance.py", "badge_security"), ("badge_security.py", "verify_payload"),
    ("siren.py", "def trigger"), ("ppe_detect.py", "def detect_ppe"), ("templates/index.html", "btnLogoutMobile"), ("static/app.js", "pollAlarmState"),
    ("static/style.css", "chart-svg"),
]
for path, marker in files:
    if not (root / path).exists():
        problems.append(f"MISSING  {path}")
    elif not has(path, marker):
        problems.append(f"OLD VERSION  {path}  (replace it with the new file)")

for mod in ("flask", "cv2", "numpy", "ultralytics", "waitress"):
    if importlib.util.find_spec(mod) is None:
        problems.append(f"NOT INSTALLED  {mod}  ->  pip install {'opencv-python' if mod == 'cv2' else mod}")

for name in ("database.py", "safety_engine.py", "yolo11n.pt"):
    if not (root / name).exists():
        problems.append(f"MISSING  {name}")

env = root / ".env"
if env.exists() and "SECRET_KEY=" in env.read_text(encoding="utf-8", errors="ignore"):
    line = [l for l in env.read_text(encoding="utf-8").splitlines() if l.startswith("SECRET_KEY=")]
    if line and not line[0].split("=", 1)[1].strip():
        problems.append("SECRET_KEY is empty in .env")

if problems:
    print("Fix these first:\n  - " + "\n  - ".join(problems))
else:
    print("All files and packages are in place. Restart the app completely (Ctrl+C, then start it again), then press Ctrl+F5 in the browser.")