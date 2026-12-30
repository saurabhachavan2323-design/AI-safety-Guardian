"""Check that a PPE model's classes are understood by the safety engine.

    python check_ppe_model.py                 (checks ppe_model.pt)
    python check_ppe_model.py path\\to\\best.pt
"""
import sys
from pathlib import Path

from ultralytics import YOLO


def classify(label):
    """Same name matching as safety_engine.detect_ppe_from_model."""
    norm = label.lower().replace("_", "-").replace(" ", "-").strip()
    negated = norm.startswith(("no-", "not-", "without-", "missing-")) or "-without-" in norm
    if "helmet" in norm or "hardhat" in norm or "hard-hat" in norm:
        item = "helmet"
    elif "vest" in norm or "jacket" in norm or "hi-vis" in norm:
        item = "vest"
    elif "glove" in norm:
        item = "gloves"
    elif "mask" in norm or "respirator" in norm:
        item = "mask"
    else:
        return None, False
    return item, negated


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "ppe_model.pt")
    if not path.exists():
        sys.exit(f"{path} not found. Train one with train_ppe.py, or pass the path to your .pt file.")
    names = YOLO(str(path)).names
    print(f"Model: {path}  ({len(names)} classes)\n")
    seen = {}
    for cid, label in names.items():
        item, negated = classify(label)
        if item:
            seen.setdefault(item, set()).add("NO" if negated else "OK")
            print(f"  {label:<22} -> {item} ({'missing' if negated else 'worn'})")
        else:
            print(f"  {label:<22} -> ignored (not a PPE item the app checks)")
    print()
    problems = 0
    for item in ("helmet", "vest"):
        kinds = seen.get(item, set())
        if not kinds:
            print(f"PROBLEM: no class for {item}. The app cannot check it.")
            problems += 1
        elif kinds == {"OK"}:
            print(f"NOTE: {item}: only 'worn' class. A worker with no {item} is only noticed when the item is NOT detected, "
                  f"which is less reliable than a model that also has a 'NO-{item}' class.")
    for item in ("gloves", "mask"):
        if item not in seen:
            print(f"Info: no {item} class, so {item} cannot be checked (only needed if you require it).")
    print("\nResult:", "OK to use" if not problems else "fix the problems above first")


if __name__ == "__main__":
    main()