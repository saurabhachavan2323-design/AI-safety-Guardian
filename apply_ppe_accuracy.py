"""Sharper PPE detection (run once from the folder that contains app.py):

    python apply_ppe_accuracy.py

  * person + PPE detection run at 640 px instead of 416 px
  * second pass: every worker who is small/far away is cropped and re-checked by the PPE model
  * settings can be tuned with environment variables:
        PERSON_IMGSZ (640)  PPE_IMGSZ (640)  PERSON_CONF (0.40)  PPE_CONF (0.30)
        PPE_CROP_PASS (1)   PPE_CROP_MAX (4)
Needs a trained model (ppe_model.pt) to have any effect: see train_ppe.py.
Saves app.py.before-ppe-accuracy first. Nothing is written unless every edit can be applied.
"""
import shutil
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent / "app.py"
MARK = "# --- sharper PPE detection ---"


def once(t, old, new, label):
    n = t.count(old)
    if n != 1:
        sys.exit(f"Could not patch ({label}): expected 1 match, found {n}. Nothing was changed. "
                 "Your app.py differs from the one this script expects: send it to me and I will adapt the script.")
    return t.replace(old, new, 1)


CONSTANTS = '''REQUIRED_PPE = _parse_required_ppe()
''' + MARK + '''
PERSON_IMGSZ = int(os.environ.get("PERSON_IMGSZ", "640") or 640)
PPE_IMGSZ = int(os.environ.get("PPE_IMGSZ", "640") or 640)
PERSON_CONF = float(os.environ.get("PERSON_CONF", "0.40") or 0.40)
PPE_CONF = float(os.environ.get("PPE_CONF", "0.30") or 0.30)
PPE_CROP_PASS = os.environ.get("PPE_CROP_PASS", "1") != "0"
PPE_CROP_MAX = int(os.environ.get("PPE_CROP_MAX", "4") or 4)'''

CROP_PASS = '''ppe_boxes.append((cname, [float(v) for v in item.xyxy[0].tolist()]))
            if PPE_CROP_PASS and results:
                # second look at small / distant workers: crop each one and let the PPE model see it larger
                _names = results[0].names
                _people = [
                    [float(v) for v in b.xyxy[0].tolist()]
                    for b in results[0].boxes
                    if _names.get(int(b.cls[0].item()), "") == "person"
                ]
                for px1, py1, px2, py2 in _people[:PPE_CROP_MAX]:
                    if (py2 - py1) > 0.6 * FRAME_HEIGHT:
                        continue  # close workers are already read well from the full frame
                    mx, my = (px2 - px1) * 0.15, (py2 - py1) * 0.10
                    cx1, cy1 = max(0, int(px1 - mx)), max(0, int(py1 - my))
                    cx2, cy2 = min(FRAME_WIDTH, int(px2 + mx)), min(FRAME_HEIGHT, int(py2 + my))
                    if cx2 - cx1 < 24 or cy2 - cy1 < 24:
                        continue
                    crop_res = ppe_model.predict(source=raw_frame[cy1:cy2, cx1:cx2], conf=PPE_CONF, imgsz=PPE_IMGSZ, verbose=False)
                    if crop_res:
                        for crop_item in crop_res[0].boxes:
                            crop_cid = int(crop_item.cls[0].item())
                            bx1, by1, bx2, by2 = [float(v) for v in crop_item.xyxy[0].tolist()]
                            ppe_boxes.append((crop_res[0].names.get(crop_cid, str(crop_cid)), [bx1 + cx1, by1 + cy1, bx2 + cx1, by2 + cy1]))'''


def main():
    if not APP.exists():
        sys.exit(f"Missing {APP}. Run this script from the project folder that contains app.py.")
    t = APP.read_text(encoding="utf-8")
    if MARK in t:
        print("Already applied, nothing to do.")
        return
    t = once(t, "REQUIRED_PPE = _parse_required_ppe()", CONSTANTS, "settings")
    t = once(t, "results = model.predict(source=raw_frame, conf=0.4, imgsz=416, verbose=False)",
             "results = model.predict(source=raw_frame, conf=PERSON_CONF, imgsz=PERSON_IMGSZ, verbose=False)", "person detection")
    t = once(t, "ppe_res = ppe_model.predict(source=raw_frame, conf=0.35, imgsz=416, verbose=False)",
             "ppe_res = ppe_model.predict(source=raw_frame, conf=PPE_CONF, imgsz=PPE_IMGSZ, verbose=False)", "ppe detection")
    t = once(t, "ppe_boxes.append((cname, [float(v) for v in item.xyxy[0].tolist()]))", CROP_PASS, "crop pass")
    import ast
    ast.parse(t)
    bak = APP.with_name(APP.name + ".before-ppe-accuracy")
    if not bak.exists():
        shutil.copy2(APP, bak)
    APP.write_text(t, encoding="utf-8")
    print(f"app.py: patched (backup: {bak.name})")
    print("Done. Restart the app. Install a trained model as ppe_model.pt for this to matter (see train_ppe.py).")


if __name__ == "__main__":
    main()