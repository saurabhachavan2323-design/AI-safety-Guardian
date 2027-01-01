import threading
import time
import cv2
import numpy as np


FRAME_WIDTH = 640
FRAME_HEIGHT = 480

# BGR colors for OpenCV drawing
ZONE_COLORS = {
    "safe": (92, 184, 31),        # green
    "dangerous": (26, 156, 240),  # amber/orange
    "restricted": (68, 47, 220),  # red
}

RULE_DEFINITIONS = {
    "NO_HELMET": {
        "title": "DANGER: Missing Safety Helmet",
        "severity": "high",
        "alert_type": "ppe_helmet",
    },
    "NO_VEST": {
        "title": "DANGER: Missing Safety Vest",
        "severity": "high",
        "alert_type": "ppe_vest",
    },
    "NO_GLOVES": {
        "title": "DANGER: Missing Safety Gloves",
        "severity": "high",
        "alert_type": "ppe_gloves",
    },
    "NO_MASK": {
        "title": "DANGER: Missing Safety Mask",
        "severity": "high",
        "alert_type": "ppe_mask",
    },
    "NO_SHOES": {
        "title": "DANGER: Missing Safety Shoes",
        "severity": "high",
        "alert_type": "ppe_shoes",
    },
    "RESTRICTED_ZONE": {
        "title": "Restricted area entry",
        "severity": "critical",
        "alert_type": "zone_restricted",
    },
    "DANGEROUS_ZONE": {
        "title": "Dangerous area entry",
        "severity": "high",
        "alert_type": "zone_dangerous",
    },
    "FIRE_EMERGENCY": {
        "title": "EMERGENCY: Fire / Flame Detected",
        "severity": "critical",
        "alert_type": "fire_emergency",
    },
    "WORKER_FALL": {
        "title": "EMERGENCY: Worker Fall Detected",
        "severity": "critical",
        "alert_type": "worker_fall",
    },
    "PROHIBITED_PHONE": {
        "title": "Prohibited mobile phone in work area",
        "severity": "low",
        "alert_type": "safety_rule_phone",
    },
}


def _clip_box(x1, y1, x2, y2, width=FRAME_WIDTH, height=FRAME_HEIGHT):
    """Clamp bounding box coordinates within frame dimensions."""
    cx1 = max(0, min(int(x1), width - 1))
    cy1 = max(0, min(int(y1), height - 1))
    cx2 = max(cx1 + 1, min(int(x2), width))
    cy2 = max(cy1 + 1, min(int(y2), height))
    return cx1, cy1, cx2, cy2


def _mask_ratio(hsv_roi, lower, upper):
    """Return the fraction of pixels in hsv_roi falling within [lower, upper]."""
    if hsv_roi.size == 0:
        return 0.0
    mask = cv2.inRange(hsv_roi, np.array(lower, dtype=np.uint8), np.array(upper, dtype=np.uint8))
    return float(np.count_nonzero(mask)) / float(mask.size)


def _check_glove_roi(bgr_roi):
    """Check if a hand/wrist crop shows colored industrial safety gloves (not bare skin or white wall)."""
    if bgr_roi.size == 0:
        return False
    hsv = cv2.cvtColor(bgr_roi, cv2.COLOR_BGR2HSV)
    skin_ratio = _mask_ratio(hsv, (0, 35, 70), (22, 165, 255))
    glove_ratio = (
        _mask_ratio(hsv, (88, 60, 55), (132, 255, 255))   # blue nitrile / safety gloves
        + _mask_ratio(hsv, (18, 85, 75), (38, 255, 255))   # yellow safety / leather gloves
        + _mask_ratio(hsv, (4, 115, 80), (17, 255, 255))   # orange heavy-duty gloves
        + _mask_ratio(hsv, (39, 70, 60), (87, 255, 255))   # green chemical gloves
        + _mask_ratio(hsv, (168, 120, 75), (179, 255, 255))# red insulated gloves
    )
    return glove_ratio >= 0.16 and glove_ratio > (skin_ratio * 0.85)


def _normalize_bgr(bgr_roi):
    """Apply subtle CLAHE luminance normalization to improve PPE detection in dim or harsh lighting."""
    if bgr_roi.size == 0:
        return bgr_roi
    try:
        lab = cv2.cvtColor(bgr_roi, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
        l2 = clahe.apply(l)
        return cv2.cvtColor(cv2.merge((l2, a, b)), cv2.COLOR_LAB2BGR)
    except Exception:
        return bgr_roi


def _check_shoes_roi(bgr_roi):
    """Check if lower-foot ROI shows closed industrial safety boots/shoes (not bare skin)."""
    if bgr_roi.size == 0:
        return False
    hsv = cv2.cvtColor(_normalize_bgr(bgr_roi), cv2.COLOR_BGR2HSV)
    skin_ratio = _mask_ratio(hsv, (0, 30, 75), (22, 160, 255))
    boot_ratio = (
        _mask_ratio(hsv, (0, 0, 12), (179, 90, 95))      # black / dark charcoal safety boots
        + _mask_ratio(hsv, (6, 40, 25), (24, 200, 145))   # brown / tan leather safety boots
        + _mask_ratio(hsv, (18, 75, 70), (36, 255, 255))  # yellow/high-vis toe boots
    )
    return boot_ratio >= 0.22 and skin_ratio < 0.25


def detect_ppe_hsv(frame, person_box):
    """Estimate Helmet, Safety Vest, Gloves, Mask, and Safety Shoes presence using adaptive multi-region HSV analysis."""
    fh, fw = frame.shape[:2]
    x1, y1, x2, y2 = _clip_box(*person_box, width=fw, height=fh)
    w = x2 - x1
    h = y2 - y1
    if w < 24 or h < 48:
        return False, False, False, False, False

    aspect = float(w) / float(max(1, h))
    is_closeup = (y2 >= fh - 12 and aspect >= 0.45) or aspect >= 0.58

    # 1. Helmet ROI (adapts slightly between full-body CCTV and close-up webcam framing)
    hy1_f, hy2_f = (0.00, 0.27) if is_closeup else (0.01, 0.22)
    hx1, hy1, hx2, hy2 = _clip_box(x1 + 0.26 * w, max(0, y1 - 0.02 * h) if not is_closeup else y1, x2 - 0.26 * w, y1 + hy2_f * h, width=fw, height=fh)
    if not is_closeup:
        hx1, hy1, hx2, hy2 = _clip_box(x1 + 0.26 * w, y1 + hy1_f * h, x2 - 0.26 * w, y1 + hy2_f * h, width=fw, height=fh)
    head_bgr = _normalize_bgr(frame[hy1:hy2, hx1:hx2])
    helmet_ok = False
    if head_bgr.size > 0:
        head_hsv = cv2.cvtColor(head_bgr, cv2.COLOR_BGR2HSV)
        colored_helmet = (
            _mask_ratio(head_hsv, (18, 85, 75), (38, 255, 255))     # yellow hard hat
            + _mask_ratio(head_hsv, (39, 85, 70), (78, 255, 255))   # lime/green hard hat
            + _mask_ratio(head_hsv, (0, 128, 80), (15, 255, 255))   # orange/red hard hat (high S rejects skin)
            + _mask_ratio(head_hsv, (166, 125, 80), (179, 255, 255))# red wrap-around
            + _mask_ratio(head_hsv, (92, 80, 65), (132, 255, 255))  # blue hard hat
        )
        white_helmet = _mask_ratio(head_hsv, (0, 0, 222), (179, 30, 255))
        helmet_ok = colored_helmet >= 0.17 or white_helmet >= 0.44

    # 2. Mask ROI: tightly centered on mouth/nose (avoids neck & background walls)
    my1_f, my2_f = (0.17, 0.30) if is_closeup else (0.14, 0.23)
    mx1, my1, mx2, my2 = _clip_box(x1 + 0.35 * w, y1 + my1_f * h, x2 - 0.35 * w, y1 + my2_f * h, width=fw, height=fh)
    face_bgr = frame[my1:my2, mx1:mx2]
    mask_ok = False
    if face_bgr.size > 0:
        face_hsv = cv2.cvtColor(face_bgr, cv2.COLOR_BGR2HSV)
        skin_ratio = _mask_ratio(face_hsv, (0, 35, 70), (22, 165, 255))
        colored_mask = (
            _mask_ratio(face_hsv, (84, 55, 65), (128, 255, 255))   # surgical/respirator blue/teal
            + _mask_ratio(face_hsv, (42, 55, 65), (83, 255, 255))   # green medical mask
        )
        white_mask = _mask_ratio(face_hsv, (0, 0, 215), (179, 28, 255))  # white N95/KN95 mask
        mask_ok = (colored_mask >= 0.24 or white_mask >= 0.36) and skin_ratio < 0.32

    # 3. Vest ROI: torso (hi-vis yellow-green, safety orange, fluorescent yellow + reflective strips)
    ty1_f, ty2_f = (0.34, 0.88) if is_closeup else (0.25, 0.61)
    tx1, ty1, tx2, ty2 = _clip_box(x1 + 0.18 * w, y1 + ty1_f * h, x2 - 0.18 * w, y1 + ty2_f * h, width=fw, height=fh)
    torso_bgr = frame[ty1:ty2, tx1:tx2]
    vest_ok = False
    if torso_bgr.size > 0:
        torso_hsv = cv2.cvtColor(torso_bgr, cv2.COLOR_BGR2HSV)
        hivis_ratio = (
            _mask_ratio(torso_hsv, (22, 85, 80), (65, 255, 255))    # high-vis yellow-green / lime
            + _mask_ratio(torso_hsv, (3, 120, 85), (21, 255, 255))  # high-vis safety orange
        )
        reflective_ratio = _mask_ratio(torso_hsv, (0, 0, 210), (179, 28, 255))
        vest_ok = hivis_ratio >= 0.15 or (hivis_ratio >= 0.09 and (hivis_ratio + reflective_ratio * 0.6) >= 0.17)

    # 4. Gloves ROIs: outer left and right hand/wrist areas (avoids torso shirt false positives)
    gy1_f, gy2_f = (0.55, 0.96) if is_closeup else (0.43, 0.67)
    lx1, ly1, lx2, ly2 = _clip_box(x1 + 0.02 * w, y1 + gy1_f * h, x1 + 0.23 * w, y1 + gy2_f * h, width=fw, height=fh)
    rx1, ry1, rx2, ry2 = _clip_box(x2 - 0.23 * w, y1 + gy1_f * h, x2 - 0.02 * w, y1 + gy2_f * h, width=fw, height=fh)
    gloves_ok = _check_glove_roi(frame[ly1:ly2, lx1:lx2]) or _check_glove_roi(frame[ry1:ry2, rx1:rx2])
    if not gloves_ok and is_closeup:
        cx1, cy1, cx2, cy2 = _clip_box(x1 + 0.28 * w, y1 + 0.66 * h, x2 - 0.28 * w, y1 + 0.96 * h, width=fw, height=fh)
        gloves_ok = _check_glove_roi(frame[cy1:cy2, cx1:cx2])

    # 5. Safety Shoes ROI: bottom of person box (when feet are visible in full-body view)
    shoes_ok = True if is_closeup else False
    if not is_closeup:
        sx1, sy1, sx2, sy2 = _clip_box(x1 + 0.14 * w, y1 + 0.84 * h, x2 - 0.14 * w, y2, width=fw, height=fh)
        shoes_ok = _check_shoes_roi(frame[sy1:sy2, sx1:sx2])

    return helmet_ok, vest_ok, gloves_ok, mask_ok, shoes_ok


class PPEStabilizer:
    """Temporal majority filter reducing single-frame flicker in PPE kit detection."""

    def __init__(self, window=5, ttl_seconds=2.5):
        self.window = max(1, int(window))
        self.ttl_seconds = float(ttl_seconds)
        self._history = {}
        self._lock = threading.Lock()

    def smooth(self, track_key, raw_tuple):
        now = time.monotonic()
        with self._lock:
            entry = self._history.get(track_key)
            if not entry or (now - entry["ts"]) > self.ttl_seconds:
                entry = {"ts": now, "frames": []}
                self._history[track_key] = entry
            entry["ts"] = now
            entry["frames"].append(tuple(bool(v) for v in raw_tuple))
            if len(entry["frames"]) > self.window:
                entry["frames"].pop(0)
            n = len(entry["frames"])
            need = (n // 2) + 1
            return tuple(sum(1 for f in entry["frames"] if f[i]) >= need for i in range(len(raw_tuple)))


def detect_ppe_from_model(person_box, ppe_boxes):
    """Match custom PPE model detections (helmet, vest, gloves, mask) to a person box.

    Understands class names such as "Hardhat", "NO-Hardhat", "Safety Vest", "NO-Safety Vest",
    "no_mask", "Gloves". A negative class ("NO-...") always wins over a positive one.
    """
    px1, py1, px2, py2 = person_box
    pad_x = (px2 - px1) * 0.15
    pad_y = (py2 - py1) * 0.10

    found = {"helmet": False, "vest": False, "gloves": False, "mask": False, "shoes": False}
    explicit_no = {"helmet": False, "vest": False, "gloves": False, "mask": False, "shoes": False}

    for label, (bx1, by1, bx2, by2) in ppe_boxes:
        cx = (bx1 + bx2) / 2.0
        cy = (by1 + by2) / 2.0
        inside = (px1 - pad_x <= cx <= px2 + pad_x) and (py1 - pad_y <= cy <= py2 + pad_y)
        if not inside:
            continue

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
        elif "shoe" in norm or "boot" in norm or "footwear" in norm:
            item = "shoes"
        else:
            continue
        if negated:
            explicit_no[item] = True
        else:
            found[item] = True

    return tuple(found[k] and not explicit_no[k] for k in ("helmet", "vest", "gloves", "mask", "shoes"))


def detect_fire_hsv(frame):
    """Detect high-intensity orange/yellow/white flame regions for emergency alerts."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    flame_mask = cv2.inRange(hsv, np.array((0, 150, 215), dtype=np.uint8), np.array((26, 255, 255), dtype=np.uint8))
    core_mask = cv2.inRange(hsv, np.array((10, 80, 248), dtype=np.uint8), np.array((35, 255, 255), dtype=np.uint8))

    kernel = np.ones((5, 5), np.uint8)
    flame_clean = cv2.morphologyEx(flame_mask, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(flame_clean, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    fire_boxes = []
    frame_area = float(frame.shape[0] * frame.shape[1])
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < frame_area * 0.025:
            continue
        x, y, w, h = cv2.boundingRect(cnt)
        core_roi = core_mask[y:y + h, x:x + w]
        core_ratio = float(np.count_nonzero(core_roi)) / float(max(1, core_roi.size))
        if core_ratio >= 0.12:
            fire_boxes.append((x, y, x + w, y + h))
    return fire_boxes


def check_person_zones(box, zones):
    """Return active zones overlapped by a bounding box (center or >=25% area overlap)."""
    px1, py1, px2, py2 = box
    cx = (px1 + px2) / 2.0
    cy = (py1 + py2) / 2.0
    box_area = max(1.0, (px2 - px1) * (py2 - py1))

    matched = []
    for z in zones:
        if not z.get("enabled", 1):
            continue
        zx1, zy1, zx2, zy2 = z["x1"], z["y1"], z["x2"], z["y2"]
        center_in = (zx1 <= cx <= zx2) and (zy1 <= cy <= zy2)

        ix1 = max(px1, zx1)
        iy1 = max(py1, zy1)
        ix2 = min(px2, zx2)
        iy2 = min(py2, zy2)
        inter_area = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        overlap_ratio = inter_area / box_area

        if center_in or overlap_ratio >= 0.25:
            matched.append(z)
    return matched


def draw_zones(frame, zones):
    """Draw configured safety zone border & label without darkening the camera view."""
    for z in zones:
        if not z.get("enabled", 1):
            continue
        color = ZONE_COLORS.get(z["zone_type"], (200, 200, 200))
        x1, y1, x2, y2 = int(z["x1"]), int(z["y1"]), int(z["x2"]), int(z["y2"])
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        label = f"{z['name']} ({z['zone_type'].upper()})"
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
        cv2.rectangle(frame, (x1, max(0, y1 - th - 8)), (min(FRAME_WIDTH, x1 + tw + 10), y1), color, -1)
        cv2.putText(
            frame,
            label,
            (x1 + 5, max(12, y1 - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )


def draw_worker_box(frame, worker):
    """Draw reference-style bounding box + Helmet/Vest/Gloves/Mask HUD checklist card."""
    x1, y1, x2, y2 = [int(v) for v in worker["box"]]
    has_violation = len(worker["violations"]) > 0
    box_color = (40, 40, 225) if has_violation else (60, 185, 60)

    cv2.rectangle(frame, (x1, y1), (x2, y2), box_color, 2)

    header = f"DANGER! Worker {worker['confidence']:.0f}%" if has_violation else f"SAFE Worker {worker['confidence']:.0f}%"
    (tw, th), _ = cv2.getTextSize(header, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
    top_y = max(th + 8, y1)
    cv2.rectangle(frame, (x1, top_y - th - 8), (min(FRAME_WIDTH, x1 + tw + 12), top_y), box_color, -1)
    cv2.putText(frame, header, (x1 + 6, top_y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1, cv2.LINE_AA)

    if not worker.get("ppe_checked", True):
        return

    # Translucent PPE checklist HUD card (inspired by reference image)
    card_w = min(185, max(150, x2 - x1))
    card_h = 84
    cx1 = max(4, min(x1 + 6, FRAME_WIDTH - card_w - 4))
    cy2 = min(FRAME_HEIGHT - 4, y2 - 6)
    cy1 = max(4, cy2 - card_h)

    overlay = frame.copy()
    card_bg = (22, 24, 125) if has_violation else (24, 98, 34)
    cv2.rectangle(overlay, (cx1, cy1), (cx1 + card_w, cy2), card_bg, -1)
    cv2.addWeighted(overlay, 0.68, frame, 0.32, 0, frame)
    cv2.rectangle(frame, (cx1, cy1), (cx1 + card_w, cy2), box_color, 1)

    items = [
        ("Helmet", "helmet", worker["helmet_ok"]),
        ("Safety Vest", "vest", worker["vest_ok"]),
        ("Gloves", "gloves", worker["gloves_ok"]),
        ("Mask", "mask", worker["mask_ok"]),
        ("Shoes", "shoes", worker.get("shoes_ok", True)),
    ]
    required = worker.get("required", ["helmet", "vest", "gloves", "mask"])
    for row_i, (name, key, ok) in enumerate(items):
        ry = cy1 + 18 + row_i * 19
        cv2.putText(frame, name, (cx1 + 8, ry), cv2.FONT_HERSHEY_SIMPLEX, 0.43, (245, 250, 255), 1, cv2.LINE_AA)
        needed = key in required
        status_txt = "OK" if ok else ("NO" if needed else "-")
        status_col = (140, 255, 160) if ok else ((120, 140, 255) if needed else (190, 190, 190))
        cv2.putText(frame, status_txt, (cx1 + card_w - 30, ry), cv2.FONT_HERSHEY_SIMPLEX, 0.43, status_col, 1, cv2.LINE_AA)
    if worker.get("fall_detected"):
        cv2.putText(frame, "FALL DETECTED!", (x1, max(20, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 255), 2, cv2.LINE_AA)


def evaluate_frame(
    frame, yolo_results, zones, ppe_model_boxes=None, ppe_mode="hsv",
    required_ppe=("helmet", "vest", "gloves", "mask", "shoes"), stabilizer=None, camera_id=0,
):
    """
    Analyze detections against PPE rules (Helmet, Vest, Gloves, Mask),
    zone boundaries, and fire emergency rules.
    """
    annotated = frame.copy()
    draw_zones(annotated, zones)

    detections = []
    person_boxes = []
    phone_boxes = []

    boxes = yolo_results[0].boxes if yolo_results else []
    names = yolo_results[0].names if yolo_results else {}

    for item in boxes:
        class_id = int(item.cls[0].item())
        class_name = names.get(class_id, str(class_id))
        confidence = round(float(item.conf[0].item()) * 100.0, 1)
        coords = [float(v) for v in item.xyxy[0].tolist()]

        detections.append({"class": class_name, "confidence": confidence})

        lower_name = class_name.lower()
        if lower_name == "person":
            person_boxes.append((coords, confidence))
        else:
            if lower_name == "cell phone":
                phone_boxes.append((coords, confidence))
            x1, y1, x2, y2 = _clip_box(*coords)
            box_color = (0, 190, 255) if lower_name == "cell phone" else (180, 140, 90)
            cv2.rectangle(annotated, (x1, y1), (x2, y2), box_color, 1)
            cv2.putText(
                annotated,
                f"{class_name} {confidence:.0f}%",
                (x1, max(14, y1 - 4)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.42,
                box_color,
                1,
                cv2.LINE_AA,
            )

    workers = []
    frame_violations = []
    helmet_ok_count = 0
    vest_ok_count = 0
    gloves_ok_count = 0
    mask_ok_count = 0
    compliant_count = 0

    for idx, (coords, conf) in enumerate(person_boxes, start=1):
        ppe_active = ppe_mode != "off"
        if not ppe_active:
            helmet_ok = vest_ok = gloves_ok = mask_ok = shoes_ok = False
        elif ppe_model_boxes is not None:
            raw_ppe = detect_ppe_from_model(coords, ppe_model_boxes)
            helmet_ok, vest_ok, gloves_ok, mask_ok, shoes_ok = stabilizer.smooth((camera_id, idx), raw_ppe) if stabilizer else raw_ppe
        else:
            raw_ppe = detect_ppe_hsv(frame, coords)
            helmet_ok, vest_ok, gloves_ok, mask_ok, shoes_ok = stabilizer.smooth((camera_id, idx), raw_ppe) if stabilizer else raw_ppe
        ppe_flags = {"helmet": helmet_ok, "vest": vest_ok, "gloves": gloves_ok, "mask": mask_ok, "shoes": shoes_ok}
        required_ok = all(ppe_flags[k] for k in required_ppe) if ppe_active else True

        matched_zones = check_person_zones(coords, zones)
        zone_types = {z["zone_type"] for z in matched_zones}
        in_high_risk = "restricted" in zone_types or "dangerous" in zone_types
        require_ppe = any(z.get("require_ppe", 1) for z in matched_zones) if matched_zones else True

        bw = coords[2] - coords[0]
        bh = coords[3] - coords[1]
        fall_detected = bool(bw >= 60 and bh >= 28 and (bw / float(bh)) >= 1.18)
        primary_zone = matched_zones[0]["name"] if matched_zones else "PPE Inspection Zone"

        worker_violations = []
        if require_ppe and ppe_active:
            missing_rules = [
                ("helmet", helmet_ok, "NO_HELMET", "helmet"),
                ("vest", vest_ok, "NO_VEST", "safety vest"),
                ("gloves", gloves_ok, "NO_GLOVES", "safety gloves"),
                ("mask", mask_ok, "NO_MASK", "safety mask"),
                ("shoes", shoes_ok, "NO_SHOES", "safety shoes"),
            ]
            for item_key, is_ok, rule_code, item_label in missing_rules:
                if item_key in required_ppe and not is_ok:
                    worker_violations.append({
                        "rule": rule_code,
                        "title": RULE_DEFINITIONS[rule_code]["title"],
                        "severity": "critical" if "restricted" in zone_types else "high",
                        "alert_type": RULE_DEFINITIONS[rule_code]["alert_type"],
                        "zone": primary_zone,
                        "confidence": conf,
                        "message": f"DANGER: Worker #{idx} missing {item_label} in {primary_zone}.",
                    })

        for z in matched_zones:
            if z["zone_type"] == "restricted":
                worker_violations.append({
                    "rule": "RESTRICTED_ZONE",
                    "title": RULE_DEFINITIONS["RESTRICTED_ZONE"]["title"],
                    "severity": "critical",
                    "alert_type": RULE_DEFINITIONS["RESTRICTED_ZONE"]["alert_type"],
                    "zone": z["name"],
                    "confidence": conf,
                    "message": f"Worker #{idx} entered restricted zone '{z['name']}'.",
                })
            elif z["zone_type"] == "dangerous":
                worker_violations.append({
                    "rule": "DANGEROUS_ZONE",
                    "title": RULE_DEFINITIONS["DANGEROUS_ZONE"]["title"],
                    "severity": "critical" if not required_ok else "high",
                    "alert_type": RULE_DEFINITIONS["DANGEROUS_ZONE"]["alert_type"],
                    "zone": z["name"],
                    "confidence": conf,
                    "message": f"Worker #{idx} entered dangerous area '{z['name']}'.",
                })

        if fall_detected:
            fall_zone = matched_zones[0]["name"] if matched_zones else "Facility"
            worker_violations.append({
                "rule": "WORKER_FALL",
                "title": RULE_DEFINITIONS["WORKER_FALL"]["title"],
                "severity": RULE_DEFINITIONS["WORKER_FALL"]["severity"],
                "alert_type": RULE_DEFINITIONS["WORKER_FALL"]["alert_type"],
                "zone": fall_zone,
                "confidence": conf,
                "message": f"Worker #{idx} fell down in {fall_zone}! Immediate assistance required.",
            })

        if helmet_ok:
            helmet_ok_count += 1
        if vest_ok:
            vest_ok_count += 1
        if gloves_ok:
            gloves_ok_count += 1
        if mask_ok:
            mask_ok_count += 1
        if not worker_violations:
            compliant_count += 1

        zone_label = ", ".join(z["name"] for z in matched_zones) if matched_zones else ""
        worker_info = {
            "id": idx,
            "box": coords,
            "confidence": conf,
            "helmet_ok": helmet_ok,
            "vest_ok": vest_ok,
            "gloves_ok": gloves_ok,
            "mask_ok": mask_ok,
            "shoes_ok": shoes_ok,
            "zones": [z["name"] for z in matched_zones],
            "zone_types": [z["zone_type"] for z in matched_zones],
            "zone_label": zone_label,
            "compliant": len(worker_violations) == 0,
            "fall_detected": fall_detected,
            "ppe_checked": ppe_active,
            "required": list(required_ppe),
            "violations": worker_violations,
        }
        workers.append(worker_info)
        frame_violations.extend(worker_violations)
        draw_worker_box(annotated, worker_info)

    # Fire / Flame Emergency check
    fire_boxes = detect_fire_hsv(frame)
    for fx1, fy1, fx2, fy2 in fire_boxes:
        cv2.rectangle(annotated, (fx1, fy1), (fx2, fy2), (0, 0, 255), 3)
        cv2.putText(annotated, "FIRE EMERGENCY!", (fx1, max(20, fy1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
    if fire_boxes:
        zone_label = zones[0]["name"] if zones else "Facility"
        frame_violations.append({
            "rule": "FIRE_EMERGENCY",
            "title": RULE_DEFINITIONS["FIRE_EMERGENCY"]["title"],
            "severity": "critical",
            "alert_type": RULE_DEFINITIONS["FIRE_EMERGENCY"]["alert_type"],
            "zone": zone_label,
            "confidence": 95.0,
            "message": f"FIRE EMERGENCY detected in {zone_label}! Evacuate immediately.",
        })

    # Prohibited mobile phone usage in chemical work areas
    for phone_coords, phone_conf in phone_boxes:
        phone_zones = check_person_zones(phone_coords, zones)
        zone_name = phone_zones[0]["name"] if phone_zones else "Production Floor"
        in_hazard = any(z["zone_type"] in ("dangerous", "restricted") for z in phone_zones)
        frame_violations.append({
            "rule": "PROHIBITED_PHONE",
            "title": RULE_DEFINITIONS["PROHIBITED_PHONE"]["title"],
            "severity": "medium" if in_hazard else "low",
            "alert_type": RULE_DEFINITIONS["PROHIBITED_PHONE"]["alert_type"],
            "zone": zone_name,
            "confidence": phone_conf,
            "message": f"Mobile phone detected in {zone_name} (distraction / ignition risk).",
        })

    person_count = len(workers)
    compliance_rate = round((compliant_count / person_count) * 100.0, 1) if person_count > 0 else None

    ppe_summary = {
        "person_count": person_count,
        "helmet_ok": helmet_ok_count,
        "vest_ok": vest_ok_count,
        "gloves_ok": gloves_ok_count,
        "mask_ok": mask_ok_count,
        "compliant_count": compliant_count,
        "compliance_rate": compliance_rate,
        "ppe_checked": ppe_mode != "off",
    }

    return annotated, detections, workers, frame_violations, ppe_summary


class ViolationTracker:
    """Thread-safe cooldown tracker scoped by organization, camera, rule, and zone."""

    def __init__(self, cooldown_seconds=8.0):
        self.cooldown_seconds = cooldown_seconds
        self._last_logged = {}
        self._lock = threading.Lock()

    def should_log(self, org_id, camera_id, rule_code, zone_name):
        now = time.monotonic()
        key = (org_id, camera_id, rule_code, zone_name)
        with self._lock:
            last = self._last_logged.get(key, 0.0)
            if now - last >= self.cooldown_seconds:
                self._last_logged[key] = now
                return True
            return False