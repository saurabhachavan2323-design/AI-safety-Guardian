"""Print signed badge payloads (and QR images if the 'qrcode' package is installed).
Usage:  python make_badges.py CHM-101 CHM-102 ...     (needs BADGE_SECRET in the environment / .env)
"""
import os
import sys
from pathlib import Path

from badge_security import sign_code

if not os.environ.get("BADGE_SECRET"):
    sys.exit("Set BADGE_SECRET first (a long random string, kept private).")
out = Path("badges"); out.mkdir(exist_ok=True)
try:
    import qrcode
except ImportError:
    qrcode = None
for code in sys.argv[1:]:
    payload = sign_code(code)
    print(payload)
    if qrcode:
        qrcode.make(payload).save(out / f"{code}.png")
if qrcode:
    print(f"QR images saved in {out}/")
else:
    print("Install 'qrcode[pil]' to also get PNG images.")