"""Sharper PPE detection: one full-frame pass plus a closer second look at every worker.

A full frame shrunk to 640 px makes a hard hat on a distant worker only a few pixels wide. So after the
normal pass, each worker (largest first) is cropped out and shown to the PPE model enlarged. Boxes from
both passes are merged (duplicates of the same class are collapsed, highest confidence kept).

Returns [(class_name, [x1, y1, x2, y2]), ...] in full-frame pixels, the format evaluate_frame expects.
Needs a trained PPE model (ppe_model.pt) to have any effect.
"""


def _boxes_of(res, dx=0.0, dy=0.0):
    out = []
    names = getattr(res, "names", {}) or {}
    for item in res.boxes:
        cid = int(item.cls[0].item())
        x1, y1, x2, y2 = [float(v) for v in item.xyxy[0].tolist()]
        try:
            conf = float(item.conf[0].item())
        except Exception:
            conf = 0.0
        out.append((names.get(cid, str(cid)), [x1 + dx, y1 + dy, x2 + dx, y2 + dy], conf))
    return out


def _iou(a, b):
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def merge_boxes(items, iou_thr=0.5):
    """items: [(name, box, conf)]. Same-class boxes overlapping more than iou_thr collapse to the most confident."""
    kept = []
    for name, box, conf in sorted(items, key=lambda x: -x[2]):
        if any(k[0] == name and _iou(k[1], box) > iou_thr for k in kept):
            continue
        kept.append((name, box, conf))
    return kept


def person_boxes(person_results):
    people = []
    if not person_results:
        return people
    res = person_results[0]
    names = getattr(res, "names", {}) or {}
    for b in res.boxes:
        if names.get(int(b.cls[0].item()), "") == "person":
            people.append([float(v) for v in b.xyxy[0].tolist()])
    return people


def detect_ppe(ppe_model, frame, person_results, conf=0.30, imgsz=640, crop_imgsz=320,
               use_crops=True, max_crops=6, margin_x=0.15, margin_y=0.10, min_side=24):
    h, w = frame.shape[:2]
    items = []
    full = ppe_model.predict(source=frame, conf=conf, imgsz=imgsz, verbose=False)
    if full:
        items += _boxes_of(full[0])

    if use_crops:
        people = sorted(person_boxes(person_results), key=lambda b: -((b[2] - b[0]) * (b[3] - b[1])))[:max_crops]
        crops, offsets = [], []
        for x1, y1, x2, y2 in people:
            mx, my = (x2 - x1) * margin_x, (y2 - y1) * margin_y
            cx1, cy1 = max(0, int(x1 - mx)), max(0, int(y1 - my))
            cx2, cy2 = min(w, int(x2 + mx)), min(h, int(y2 + my))
            if cx2 - cx1 < min_side or cy2 - cy1 < min_side:
                continue
            crops.append(frame[cy1:cy2, cx1:cx2])
            offsets.append((cx1, cy1))
        if crops:
            res = ppe_model.predict(source=crops, conf=conf, imgsz=crop_imgsz, verbose=False)
            for r, (dx, dy) in zip(res, offsets):
                items += _boxes_of(r, dx, dy)

    return [(name, box) for name, box, _ in merge_boxes(items)]