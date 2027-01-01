import base64
import csv
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse

import cv2
import numpy as np
from flask import Flask, Response, jsonify, render_template, request, send_file, session
from ultralytics import YOLO
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    DEMO_MODE,
    EVIDENCE_DIR,
    check_password_strength,
    cleanup_orphan_and_duplicate_zones,
    get_connection,
    initialize_database,
    seed_default_zones,
)
import siren
from ppe_detect import detect_ppe
from attendance import check_out as attendance_check_out, register_attendance_routes, scan_frame as attendance_scan_frame, sync_checked_in_workers
from guardian_bot import register_guardian_routes
from user_admin import register_user_admin_routes
from plant_operations import register_plant_operations_routes
from backend_modules import register_modular_backend
from safety_engine import FRAME_HEIGHT, FRAME_WIDTH, PPEStabilizer, ViolationTracker, evaluate_frame

BASE_DIR = Path(__file__).resolve().parent
SECRET_FILE = BASE_DIR / ".secret_key"


def _load_secret_key():
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    if SECRET_FILE.exists():
        return SECRET_FILE.read_text(encoding="utf-8").strip()
    key = secrets.token_hex(32)
    SECRET_FILE.write_text(key, encoding="utf-8")
    print("WARNING: SECRET_KEY is not set, so a key was generated in .secret_key. Set SECRET_KEY in .env for production.")
    return key


app = Flask(__name__)
app.secret_key = _load_secret_key()
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.environ.get("ENABLE_HTTPS", "0") == "1" or os.environ.get("COOKIE_SECURE", "0") == "1"
)
try:
    _session_hours = max(1, int(os.environ.get("SESSION_HOURS", "8")))
except ValueError:
    _session_hours = 8
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=_session_hours)
if os.environ.get("TRUST_PROXY", "0") == "1":
    # Only enable behind your own reverse proxy (Caddy/nginx); it makes client IPs and HTTPS detection correct.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
if DEMO_MODE:
    print("WARNING: DEMO_MODE=1 is set. The demo login screen was removed from this app; DEMO_MODE only affects database seeding. Set DEMO_MODE=0.")

MODEL_PATH = BASE_DIR / "yolo11n.pt"
RECORDINGS_DIR = BASE_DIR / "recordings"
RECORDINGS_DIR.mkdir(exist_ok=True)

# Load primary YOLO model once
model = YOLO(str(MODEL_PATH))

# Load optional custom PPE YOLO model if placed alongside app.py
ppe_model = None
ppe_mode = "YOLO11n + HSV PPE Analyzer"
for candidate_name in ("ppe_model.pt", "best.pt"):
    candidate_path = BASE_DIR / candidate_name
    if candidate_path.exists():
        ppe_model = YOLO(str(candidate_path))
        ppe_mode = f"Custom PPE Model ({candidate_name})"
        break


def _parse_required_ppe(raw=None):
    valid = ("helmet", "vest", "gloves", "mask", "shoes")
    source = raw if raw is not None else os.environ.get("REQUIRED_PPE", "helmet,vest,gloves,mask,shoes")
    items = tuple(x.strip().lower() for x in str(source).split(","))
    return tuple(x for x in items if x in valid) or ("helmet", "vest", "gloves", "mask", "shoes")


REQUIRED_PPE = _parse_required_ppe()
if ppe_model is not None:
    ppe_runtime_mode = "model"
elif os.environ.get("PPE_ALLOW_HSV", "1") == "1":
    ppe_runtime_mode = "hsv"
    ppe_mode = "YOLO11n + Multi-Region HSV PPE Kit Analyzer"
else:
    ppe_runtime_mode = "off"
    ppe_mode = "PPE checks OFF - install a trained PPE model (ppe_model.pt)"
print("PPE mode:", ppe_mode, "| required items:", ", ".join(REQUIRED_PPE))

initialize_database()
ppe_stabilizer = PPEStabilizer(window=5, ttl_seconds=2.5)
# ---- detection accuracy (see .env.example) ----
PERSON_CONF = float(os.environ.get("PERSON_CONF", "0.30") or 0.30)
DETECT_IMGSZ = int(os.environ.get("DETECT_IMGSZ", "640") or 640)
PPE_CONF = float(os.environ.get("PPE_CONF", "0.30") or 0.30)
PPE_IMGSZ = int(os.environ.get("PPE_IMGSZ", "640") or 640)
PPE_CROP_IMGSZ = int(os.environ.get("PPE_CROP_IMGSZ", "320") or 320)
PPE_PERSON_CROPS = os.environ.get("PPE_PERSON_CROPS", "1") != "0"
PPE_MAX_CROPS = int(os.environ.get("PPE_MAX_CROPS", "6") or 6)

model_lock = threading.Lock()  # one inference at a time (the models are not thread-safe)
# Cameras beyond this many waiting for the model skip a frame instead of piling up.
MAX_QUEUED_FRAMES = max(1, int(os.environ.get("MAX_QUEUED_FRAMES", "4")))
_inference_slots = threading.BoundedSemaphore(MAX_QUEUED_FRAMES)
recording_lock = threading.Lock()


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class ViolationConfirmer:
    """A violation must be seen in several frames within a short window before it becomes an incident."""

    def __init__(self, window_seconds, min_hits, fire_min_hits):
        self.window = window_seconds
        self.min_hits = min_hits
        self.fire_min_hits = fire_min_hits
        self._hits = {}
        self._lock = threading.Lock()

    def hit(self, key, fire=False):
        now = time.monotonic()
        need = self.fire_min_hits if fire else self.min_hits
        with self._lock:
            dq = self._hits.setdefault(key, deque())
            dq.append(now)
            while dq and now - dq[0] > self.window:
                dq.popleft()
            return len(dq) >= need


violation_tracker = ViolationTracker(cooldown_seconds=_env_float("INCIDENT_COOLDOWN_SECONDS", 30.0))
violation_confirmer = ViolationConfirmer(
    window_seconds=_env_float("CONFIRM_WINDOW_SECONDS", 10.0),
    min_hits=int(_env_float("CONFIRM_HITS", 3)),
    fire_min_hits=int(_env_float("CONFIRM_HITS_FIRE", 3)),
)


def _stream_host_allowed(hostname):
    """Camera URLs must point at the local network (blocks cloud-metadata / internet targets)."""
    if not hostname:
        return False
    allow_public = os.environ.get("ALLOW_PUBLIC_STREAM_URLS", "0") == "1"
    try:
        infos = socket.getaddrinfo(hostname, None)
    except OSError:
        return True  # cannot resolve right now (camera/DNS offline); connecting will simply fail
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            return False
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            return False
        if ip.is_global and not allow_public:
            return False
    return True


class _StreamWorker:
    """Background frame reader keeping only the freshest frame from an RTSP/MJPEG stream."""

    def __init__(self, url):
        self.url = url
        self.lock = threading.Lock()
        self.latest_frame = None
        self.last_access = time.monotonic()
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        cap = None
        while self.running:
            if time.monotonic() - self.last_access > 25.0:
                break
            if cap is None or not cap.isOpened():
                cap = cv2.VideoCapture(self.url)
                if not cap.isOpened():
                    time.sleep(0.5)
                    continue
            ok, frame = cap.read()
            if ok and frame is not None:
                with self.lock:
                    self.latest_frame = frame
            else:
                cap.release()
                cap = None
                time.sleep(0.3)
        if cap is not None:
            cap.release()
        self.running = False

    def get_frame(self, timeout=3.0):
        self.last_access = time.monotonic()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if self.latest_frame is not None:
                    return self.latest_frame.copy()
            time.sleep(0.05)
        return None

    def stop(self):
        self.running = False


class RemoteStreamManager:
    """Manages remote HTTP/MJPEG/RTSP mobile & CCTV camera frame retrieval."""

    def __init__(self):
        self._workers = {}
        self._resolved = {}
        self._lock = threading.Lock()
        self._insecure_ssl = ssl._create_unverified_context()

    @staticmethod
    def validate_url(url):
        parsed = urlparse((url or "").strip())
        if parsed.scheme.lower() not in ("http", "https", "rtsp", "rtsps") or not parsed.netloc:
            return False
        return _stream_host_allowed(parsed.hostname)

    @staticmethod
    def normalize_ip_webcam_url(url):
        """Convert bare IP Webcam homepage URL (e.g. http://ip:8080/) to /shot.jpg."""
        u = (url or "").strip()
        if not u:
            return u
        parsed = urlparse(u)
        if parsed.scheme.lower() in ("http", "https") and parsed.path in ("", "/"):
            return u.rstrip("/") + "/shot.jpg"
        return u

    @staticmethod
    def _candidate_urls(url):
        u = (url or "").strip()
        parsed = urlparse(u)
        if parsed.scheme.lower() not in ("http", "https"):
            return [u]
        base = f"{parsed.scheme}://{parsed.netloc}"
        candidates = []
        if parsed.path in ("", "/"):
            candidates.extend([base + "/shot.jpg", base + "/video"])
        else:
            candidates.append(u)
            if parsed.path.lower().endswith("/video"):
                candidates.append(base + "/shot.jpg")
            elif "shot.jpg" in parsed.path.lower():
                candidates.append(base + "/video")
        # If user typed https:// for a LAN IP Webcam without TLS, also try http://
        if parsed.scheme.lower() == "https":
            http_base = f"http://{parsed.netloc}"
            for c in list(candidates):
                hc = http_base + urlparse(c).path
                if hc not in candidates:
                    candidates.append(hc)
        return candidates

    @staticmethod
    def _is_snapshot_url(url):
        lower_path = urlparse(url).path.lower()
        return any(tok in lower_path for tok in ("shot.jpg", ".jpg", ".jpeg", ".png", "snapshot"))

    def _fetch_snapshot(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": "AI-Safety-Guardian/2.0"})
        ctx = self._insecure_ssl if urlparse(url).scheme.lower() == "https" else None
        with urllib.request.urlopen(req, timeout=3.5, context=ctx) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                return None, "URL returned a web page instead of a camera image (use /shot.jpg or /video)"
            raw_bytes = resp.read(5 * 1024 * 1024)
        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return None, "Remote snapshot was not a valid image"
        return frame, None

    def grab_frame(self, camera_id, url):
        raw_url = (url or "").strip()
        if not self.validate_url(raw_url):
            return None, "Invalid stream URL (must start with http://, https://, or rtsp://)"

        with self._lock:
            cached = self._resolved.get(camera_id)
        candidates = self._candidate_urls(raw_url)
        if cached and cached in candidates:
            candidates.remove(cached)
            candidates.insert(0, cached)

        last_err = None
        for cand in candidates:
            if not self.validate_url(cand):
                continue
            if self._is_snapshot_url(cand):
                try:
                    frame, err = self._fetch_snapshot(cand)
                    if frame is not None:
                        with self._lock:
                            self._resolved[camera_id] = cand
                        return frame, None
                    last_err = err
                except Exception as exc:
                    last_err = f"Could not fetch snapshot from {cand}: {exc}"
                continue

            with self._lock:
                worker = self._workers.get(camera_id)
                if worker is None or not worker.running or worker.url != cand:
                    if worker is not None:
                        worker.stop()
                    worker = _StreamWorker(cand)
                    self._workers[camera_id] = worker

            frame = worker.get_frame(timeout=3.5)
            if frame is not None:
                with self._lock:
                    self._resolved[camera_id] = cand
                return frame, None
            last_err = f"Timed out waiting for stream frames from {cand}"

        return None, last_err or "Timed out waiting for stream frames from mobile/IP camera"


remote_streams = RemoteStreamManager()
_telemetry_lock = threading.Lock()
_last_telemetry_at = {}


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
NOTIFY_WEBHOOK_URL = os.environ.get("NOTIFY_WEBHOOK_URL", "").strip()
NOTIFY_MIN_SEVERITY = os.environ.get("NOTIFY_MIN_SEVERITY", "high").strip().lower()
NOTIFY_COOLDOWN_SECONDS = _env_int("NOTIFY_COOLDOWN_SECONDS", 120)
_SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}
_notify_lock = threading.Lock()
_last_notified = {}


def _post_json(url, data):
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=8).read()


def _send_notifications(n):
    text = (
        f"[{n['severity'].upper()}] {n['organization']} - {n['camera']}\n"
        f"{n['title']}\n{n['message']}\n{n['incident']} at {n['time']}"
    )
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        try:
            _post_json(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                {"chat_id": TELEGRAM_CHAT_ID, "text": text},
            )
        except Exception as exc:
            print("Telegram notification failed:", type(exc).__name__)
    if NOTIFY_WEBHOOK_URL.lower().startswith(("http://", "https://")):
        try:
            _post_json(NOTIFY_WEBHOOK_URL, {"text": text, **n})
        except Exception as exc:
            print("Webhook notification failed:", type(exc).__name__)


def notify_async(n):
    """Push a new incident to Telegram / webhook so nobody has to watch the dashboard."""
    if not ((TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID) or NOTIFY_WEBHOOK_URL):
        return
    if _SEVERITY_RANK.get(n["severity"], 0) < _SEVERITY_RANK.get(NOTIFY_MIN_SEVERITY, 3):
        return
    key = (n["org_id"], n["camera_id"], n["rule"], n["zone"])
    now = time.monotonic()
    with _notify_lock:
        if now - _last_notified.get(key, -1e9) < NOTIFY_COOLDOWN_SECONDS:
            return
        _last_notified[key] = now
    threading.Thread(target=_send_notifications, args=(n,), daemon=True).start()


# A camera is reported offline after this many failed reads in a row (about 3 s each).
OFFLINE_ALERT_AFTER_FAILS = max(2, _env_int("OFFLINE_ALERT_AFTER_FAILS", 6))

COLLECT_FRAMES_EVERY = _env_int("COLLECT_FRAMES_EVERY_SECONDS", 0)
COLLECT_MAX = _env_int("COLLECT_MAX_FRAMES", 5000)
DATASET_DIR = BASE_DIR / "dataset_raw"
_last_collected = {}
_collect_count = None


def _maybe_collect_frame(camera_id, frame):
    """Optionally save raw frames that contain people, to label later and train a PPE model."""
    global _collect_count
    now = time.monotonic()
    with _telemetry_lock:
        if now - _last_collected.get(camera_id, -1e9) < COLLECT_FRAMES_EVERY:
            return
        _last_collected[camera_id] = now
        if _collect_count is None:
            DATASET_DIR.mkdir(exist_ok=True)
            _collect_count = sum(1 for _ in DATASET_DIR.glob("*.jpg"))
        if _collect_count >= COLLECT_MAX:
            return
        _collect_count += 1
    cv2.imwrite(
        str(DATASET_DIR / f"cam{camera_id}_{time.strftime('%Y%m%d_%H%M%S')}_{_collect_count}.jpg"),
        frame,
        [cv2.IMWRITE_JPEG_QUALITY, 92],
    )


class BackgroundMonitorManager:
    """Runs 24/7 continuous AI inspection on configured mobile/IP cameras without browser login."""

    def __init__(self, interval_seconds=0.5):
        self.interval_seconds = interval_seconds
        self._lock = threading.Lock()
        self._threads = {}  # camera_id -> {"stop": Event, "url": str}
        self._latest = {}   # camera_id -> {"payload": dict, "error": str|None, "updated_at": float}

    def sync(self):
        """Start workers for enabled 24/7 cameras and stop removed/disabled ones."""
        connection = get_connection()
        try:
            rows = connection.execute(
                """
                SELECT id, organization_id, site_id, camera_code, name, area, stream_url
                FROM cameras
                WHERE stream_type IN ('rtsp', 'ip_webcam') AND ai_enabled = 1 AND monitor_24x7 = 1
                """
            ).fetchall()
            desired = {
                r["id"]: dict(r)
                for r in rows
                if RemoteStreamManager.validate_url(r["stream_url"])
            }
        finally:
            connection.close()

        with self._lock:
            for cid in list(self._threads.keys()):
                if cid not in desired or self._threads[cid]["url"] != desired[cid]["stream_url"]:
                    self._threads[cid]["stop"].set()
                    self._threads.pop(cid, None)

            for cid, cam in desired.items():
                if cid not in self._threads:
                    stop_ev = threading.Event()
                    t = threading.Thread(
                        target=self._worker_loop,
                        args=(cid, cam["stream_url"], stop_ev),
                        daemon=True,
                    )
                    self._threads[cid] = {"stop": stop_ev, "url": cam["stream_url"], "thread": t}
                    t.start()

    def stop_camera(self, camera_id):
        with self._lock:
            entry = self._threads.pop(camera_id, None)
            if entry:
                entry["stop"].set()
            self._latest.pop(camera_id, None)

    def stop_all(self):
        with self._lock:
            for entry in self._threads.values():
                entry["stop"].set()
            self._threads.clear()

    def is_running(self, camera_id):
        with self._lock:
            return camera_id in self._threads

    def active_count(self):
        with self._lock:
            return len(self._threads)

    def get_latest(self, camera_id):
        with self._lock:
            item = self._latest.get(camera_id)
            return dict(item) if item else None

    def _rediscover(self, camera_id, old_url):
        """If the phone got a new Wi-Fi IP, find it again and update the saved camera URL."""
        if os.environ.get("AUTO_RESCAN_MOBILE", "1") != "1":
            return None
        try:
            old = urlparse(old_url)
            old_port = old.port or (443 if old.scheme.lower() == "https" else 80)
            if old.scheme.lower() not in ("http", "https") or "@" in old.netloc:
                return None
            found = discover_mobile_cameras()
        except Exception:
            return None
        same_port = [f for f in found if f["port"] == old_port]
        if len(same_port) != 1 or same_port[0]["ip"] == old.hostname:
            return None
        new_url = old._replace(netloc=f"{same_port[0]['ip']}:{same_port[0]['port']}").geturl()
        conn = get_connection()
        try:
            conn.execute("UPDATE cameras SET stream_url = ? WHERE id = ?", (new_url, camera_id))
            conn.commit()
        finally:
            conn.close()
        return new_url

    @staticmethod
    def _notify_camera_state(ctx, cam_row, offline, detail=""):
        notify_async({
            "organization": ctx["org_name"], "org_id": ctx["org_id"],
            "camera": cam_row["camera_code"], "camera_id": cam_row["id"],
            "rule": "CAMERA_OFFLINE" if offline else "CAMERA_ONLINE", "zone": cam_row["area"],
            "severity": "high" if offline else "critical",  # recovery notice must pass any severity filter once
            "title": "Camera offline" if offline else "Camera back online",
            "message": (f"No video from {cam_row['name']} ({cam_row['area']}). {detail}".strip()
                        if offline else f"{cam_row['name']} is sending video again."),
            "incident": "-", "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        })

    def _worker_loop(self, camera_id, stream_url, stop_ev):
        fail_count = 0
        offline_notified = False
        last_ctx = last_cam = None
        last_rescan = 0.0
        while not stop_ev.is_set():
            connection = get_connection()
            try:
                cam_row = connection.execute(
                    "SELECT * FROM cameras WHERE id = ? AND ai_enabled = 1 AND monitor_24x7 = 1",
                    (camera_id,),
                ).fetchone()
                if not cam_row:
                    break
                org_row = connection.execute(
                    "SELECT name, industry FROM organizations WHERE id = ?",
                    (cam_row["organization_id"],),
                ).fetchone()
                ctx = {
                    "user_id": None,
                    "username": "bg-monitor",
                    "full_name": "24/7 Background Monitor",
                    "role": "system",
                    "org_id": cam_row["organization_id"],
                    "org_name": org_row["name"] if org_row else "Organization",
                    "org_industry": org_row["industry"] if org_row else "Chemical Industry",
                    "site_id": None,
                }
            finally:
                connection.close()

            last_ctx, last_cam = ctx, cam_row
            frame, err = remote_streams.grab_frame(camera_id, stream_url)
            if frame is None:
                conn2 = get_connection()
                try:
                    conn2.execute("UPDATE cameras SET status = 'offline' WHERE id = ?", (camera_id,))
                    conn2.commit()
                finally:
                    conn2.close()
                with self._lock:
                    self._latest[camera_id] = {"payload": None, "error": err or "Stream offline", "updated_at": time.time()}
                stop_ev.wait(3.0)
                fail_count += 1
                if fail_count >= OFFLINE_ALERT_AFTER_FAILS and not offline_notified:
                    offline_notified = True
                    self._notify_camera_state(ctx, cam_row, True, str(err or "")[:120])
                if fail_count >= 10 and time.monotonic() - last_rescan > 300.0:
                    last_rescan = time.monotonic()
                    new_url = self._rediscover(camera_id, stream_url)
                    if new_url:
                        print(f"Camera {camera_id}: phone address changed, reconnecting to {new_url}")
                        self.sync()
                        return
                continue

            fail_count = 0
            if offline_notified:
                offline_notified = False
                self._notify_camera_state(ctx, cam_row, False)
            try:
                payload, status = _process_camera_frame(ctx, cam_row, frame, include_metrics=False)
                if status == 200:
                    payload["background_24x7"] = True
                    with self._lock:
                        self._latest[camera_id] = {"payload": payload, "error": None, "updated_at": time.time()}
            except Exception as exc:
                with self._lock:
                    self._latest[camera_id] = {"payload": None, "error": str(exc), "updated_at": time.time()}

            stop_ev.wait(self.interval_seconds)


bg_monitors = BackgroundMonitorManager(interval_seconds=0.5)


def _get_local_subnets():
    """Return unique /24 prefixes (e.g. '192.168.1') for active IPv4 interfaces."""
    prefixes = set()
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
            prefixes.add(".".join(ip.split(".")[:3]))
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                prefixes.add(".".join(ip.split(".")[:3]))
    except Exception:
        pass
    return sorted(prefixes)


def _probe_mobile_camera(ip, port):
    """Check whether (ip, port) is serving a known mobile/IP camera stream."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.25)
    try:
        if sock.connect_ex((ip, port)) != 0:
            return None
    except Exception:
        return None
    finally:
        sock.close()

    if port in (8080, 8081):
        for suffix, label in (("/shot.jpg", "IP Webcam Snapshot"), ("/video", "MJPEG Mobile Camera"), ("/", "HTTP Camera")):
            url = f"http://{ip}:{port}{suffix}"
            try:
                req = urllib.request.Request(url, method="HEAD" if suffix == "/" else "GET")
                with urllib.request.urlopen(req, timeout=0.9) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if resp.status == 200 and ("image" in ctype or "multipart" in ctype or suffix == "/shot.jpg"):
                        return {"ip": ip, "port": port, "url": url, "label": f"{label} ({ip}:{port})"}
            except Exception:
                continue
        return {"ip": ip, "port": port, "url": f"http://{ip}:{port}/video", "label": f"Mobile HTTP Stream ({ip}:{port})"}

    if port == 4747:
        return {"ip": ip, "port": port, "url": f"http://{ip}:4747/video", "label": f"DroidCam Mobile ({ip}:4747)"}

    if port in (8554, 554):
        return {"ip": ip, "port": port, "url": f"rtsp://{ip}:{port}/live", "label": f"RTSP Mobile Camera ({ip}:{port})"}
    return None


def discover_mobile_cameras():
    """Scan local Wi-Fi/hotspot subnets for any Android/iOS IP camera stream."""
    prefixes = _get_local_subnets()
    if not prefixes:
        return []
    targets = [(f"{prefix}.{host}", port) for prefix in prefixes for host in range(1, 255) for port in (8080, 4747, 8081, 8554, 554)]
    found = []
    with ThreadPoolExecutor(max_workers=64) as pool:
        for res in pool.map(lambda t: _probe_mobile_camera(*t), targets):
            if res is not None:
                found.append(res)
    return found


def _upsert_24x7_mobile_camera(org_id, site_id, url, area="Production Floor"):
    """Register or update CAM-MOBILE-24X7 with monitor_24x7=1 and sync background worker."""
    connection = get_connection()
    try:
        existing = connection.execute(
            "SELECT id FROM cameras WHERE camera_code = 'CAM-MOBILE-24X7' AND organization_id = ?",
            (org_id,),
        ).fetchone()
        if existing:
            cam_id = existing["id"]
            connection.execute(
                "UPDATE cameras SET stream_type = 'rtsp', stream_url = ?, area = ?, ai_enabled = 1, monitor_24x7 = 1, status = 'online' WHERE id = ?",
                (url, area, cam_id),
            )
        else:
            if not site_id:
                site = connection.execute("SELECT id FROM sites WHERE organization_id = ? ORDER BY id ASC LIMIT 1", (org_id,)).fetchone()
                site_id = site["id"] if site else 1
            cur = connection.execute(
                """
                INSERT INTO cameras (
                    organization_id, site_id, camera_code, name, area,
                    stream_type, stream_url, status, ai_enabled, monitor_24x7
                ) VALUES (?, ?, 'CAM-MOBILE-24X7', 'Mobile 24/7 Inspector', ?, 'rtsp', ?, 'online', 1, 1)
                """,
                (org_id, site_id, area, url),
            )
            cam_id = cur.lastrowid
            seed_default_zones(connection.cursor(), org_id=org_id, site_id=site_id, camera_id=cam_id)
        connection.commit()
    finally:
        connection.close()
    bg_monitors.sync()
    return cam_id


def _register_env_mobile_camera():
    """Zero-UI setup: register MOBILE_CAMERA_URL or auto-discovered mobile camera on startup."""
    url = os.environ.get("MOBILE_CAMERA_URL", "").strip()
    if not url and os.environ.get("AUTO_SCAN_MOBILE", "0") == "1":
        discovered = discover_mobile_cameras()
        if discovered:
            url = discovered[0]["url"]
            print("Auto-discovered 24/7 mobile camera:", url)
    if url and not RemoteStreamManager.validate_url(url):
        print("MOBILE_CAMERA_URL ignored (must start with http://, https:// or rtsp://):", url[:60])
        return
    if not url:
        return
    _upsert_24x7_mobile_camera(1, None, url)


recording = False
video_writer = None
recording_filename = None

OFFICER_ROLES = {"super_admin", "company_admin", "manager", "safety_officer", "operator"}
ADMIN_ROLES = {"super_admin", "company_admin", "manager", "safety_officer"}


def _mask_stream_url(url):
    """Strip embedded credentials from RTSP URLs before returning to frontend."""
    if not url:
        return ""
    return re.sub(r"://[^/@]+@", "://***:***@", url)


def _log_audit(connection, ctx, action, details=""):
    connection.execute(
        """
        INSERT INTO audit_logs (organization_id, user_id, username, action, details)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            ctx["org_id"] if ctx else None,
            ctx["user_id"] if ctx else None,
            ctx["username"] if ctx else "system",
            action,
            details,
        ),
    )


def _resolve_context(connection):
    """Resolve authenticated user and enforce tenant (organization/site) scope."""
    uid = session.get("user_id")
    if not uid:
        return None
    row = connection.execute(
        """
        SELECT u.id, u.username, u.role, u.organization_id, u.site_id, u.full_name, u.active,
               o.name AS org_name, o.industry AS org_industry
        FROM users u
        LEFT JOIN organizations o ON o.id = u.organization_id
        WHERE u.id = ?
        """,
        (uid,),
    ).fetchone()
    if not row or not row["active"]:
        session.clear()
        return None

    role = row["role"]
    requested_org = request.args.get("org_id") or request.headers.get("X-Org-Id")
    if role == "super_admin":
        if requested_org and str(requested_org).isdigit():
            org_row = connection.execute(
                "SELECT id, name, industry FROM organizations WHERE id = ?",
                (int(requested_org),),
            ).fetchone()
        else:
            org_row = connection.execute(
                "SELECT id, name, industry FROM organizations ORDER BY id ASC LIMIT 1"
            ).fetchone()
        org_id = org_row["id"] if org_row else 1
        org_name = org_row["name"] if org_row else "Platform"
        org_industry = org_row["industry"] if org_row else "Chemical Industry"
        site_id = None
    else:
        org_id = row["organization_id"] or 1
        org_name = row["org_name"] or "Organization"
        org_industry = row["org_industry"] or "Chemical Industry"
        site_id = row["site_id"]

    return {
        "user_id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"] or row["username"],
        "role": role,
        "org_id": org_id,
        "org_name": org_name,
        "org_industry": org_industry,
        "site_id": site_id,
    }


def require_auth(allowed_roles=None):
    """Decorator enforcing authentication, optional role check, and tenant context."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            connection = get_connection()
            try:
                ctx = _resolve_context(connection)
                if not ctx:
                    return jsonify({"error": "Authentication required"}), 401
                if allowed_roles and ctx["role"] not in allowed_roles:
                    return jsonify({"error": "Insufficient permissions for this action"}), 403
            finally:
                connection.close()
            return fn(ctx, *args, **kwargs)
        return wrapper
    return decorator


def _scope_clause(ctx, alias=""):
    """Return SQL WHERE fragment and params enforcing org (and optional site) isolation."""
    prefix = f"{alias}." if alias else ""
    if ctx["site_id"] is not None:
        return f"{prefix}organization_id = ? AND {prefix}site_id = ?", [ctx["org_id"], ctx["site_id"]]
    return f"{prefix}organization_id = ?", [ctx["org_id"]]


def _period_clause(period, col="created_at"):
    if period == "daily":
        return f"date({col}) = date('now', 'localtime')"
    if period == "monthly":
        return f"strftime('%Y-%m', {col}) = strftime('%Y-%m', 'now', 'localtime')"
    if period == "yearly":
        return f"strftime('%Y', {col}) = strftime('%Y', 'now', 'localtime')"
    return "1=1"


def _load_zones(connection, org_id, camera_id=None):
    if camera_id is not None:
        rows = connection.execute(
            """
            SELECT z.id, z.organization_id, z.site_id, z.camera_id, z.name, z.zone_type,
                   z.x1, z.y1, z.x2, z.y2, z.enabled, z.require_ppe,
                   COALESCE(c.camera_code, '') AS camera_code,
                   COALESCE(c.name, 'Camera #' || z.camera_id) AS camera_name
            FROM zones z
            INNER JOIN cameras c ON c.id = z.camera_id
            WHERE z.organization_id = ? AND z.camera_id = ?
            ORDER BY z.id ASC
            """,
            (org_id, camera_id),
        ).fetchall()
        return [dict(r) for r in rows]  # zone fix: no borrowed zones (a camera with no zones has no zone rules)

    rows = connection.execute(
        """
        SELECT z.id, z.organization_id, z.site_id, z.camera_id, z.name, z.zone_type,
               z.x1, z.y1, z.x2, z.y2, z.enabled, z.require_ppe,
               COALESCE(c.camera_code, '') AS camera_code,
               COALESCE(c.name, 'Camera #' || z.camera_id) AS camera_name
        FROM zones z
        INNER JOIN cameras c ON c.id = z.camera_id
        WHERE z.organization_id = ?
        ORDER BY z.camera_id ASC, z.id ASC
        """,
        (org_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _load_cameras(connection, ctx):
    where, params = _scope_clause(ctx, "c")
    rows = connection.execute(
        f"""
        SELECT c.id, c.organization_id, c.site_id, c.camera_code, c.name, c.area,
               c.stream_type, c.stream_url, c.status, c.ai_enabled, c.monitor_24x7, c.last_seen,
               s.name AS site_name,
               COALESCE(
                   (SELECT z.zone_type FROM zones z WHERE z.camera_id = c.id ORDER BY z.id ASC LIMIT 1),
                   'safe'
               ) AS zone_type,
               (SELECT MAX(i.created_at) FROM incidents i WHERE i.camera_id = c.id) AS last_incident_at
        FROM cameras c
        LEFT JOIN sites s ON s.id = c.site_id
        WHERE {where}
        ORDER BY c.id ASC
        """,
        params,
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["stream_url_masked"] = _mask_stream_url(item.pop("stream_url", ""))
        item["bg_running"] = bg_monitors.is_running(item["id"])
        result.append(item)
    return result


def _load_facility_and_workers(connection, org_id):
    setting_rows = connection.execute(
        "SELECT key, value FROM facility_settings WHERE organization_id = ?",
        (org_id,),
    ).fetchall()
    facility = {row["key"]: row["value"] for row in setting_rows}
    try:
        total_workers = max(0, int(facility.get("total_workers", 0)))
    except (TypeError, ValueError):
        total_workers = 0
    facility["total_workers"] = total_workers

    sync_checked_in_workers(connection, org_id)
    worker_rows = connection.execute(
        """
        SELECT id, employee_code, full_name, department, assigned_zone,
               illness, medical_notes, fitness_status, checked_in, created_at
        FROM workers
        WHERE organization_id = ?
        ORDER BY id DESC
        """,
        (org_id,),
    ).fetchall()
    workers = [dict(row) for row in worker_rows]
    for w in workers:
        w["checked_in"] = bool(w.get("checked_in"))

    illness_reported = sum(
        1 for w in workers
        if w["illness"].strip().lower() not in ("", "none", "healthy", "nil", "n/a")
    )
    restricted_or_leave = sum(
        1 for w in workers if w["fitness_status"] in ("restricted", "leave")
    )
    fit_count = sum(1 for w in workers if w["fitness_status"] == "fit")
    restricted_count = sum(1 for w in workers if w["fitness_status"] == "restricted")
    leave_count = sum(1 for w in workers if w["fitness_status"] == "leave")

    summary = {
        "total_workers": total_workers,
        "registered_workers": len(workers),
        "illness_reported": illness_reported,
        "restricted_or_leave": restricted_or_leave,
        "fit_count": fit_count,
        "restricted_count": restricted_count,
        "leave_count": leave_count,
    }
    return facility, workers, summary


def _validate_worker_payload(data):
    employee_code = str(data.get("employee_code", "")).strip()
    full_name = str(data.get("full_name", "")).strip()
    department = str(data.get("department", "")).strip()
    assigned_zone = str(data.get("assigned_zone", "Entry / Safe Zone")).strip() or "Entry / Safe Zone"
    illness = str(data.get("illness", "None")).strip() or "None"
    medical_notes = str(data.get("medical_notes", "")).strip()
    fitness_status = str(data.get("fitness_status", "fit")).strip().lower()
    checked_in = 1 if data.get("checked_in", False) else 0

    if not employee_code or not full_name or not department:
        return None, "Employee code, full name, and department are required."
    if fitness_status not in ("fit", "restricted", "leave"):
        return None, "Fitness status must be fit, restricted, or leave."

    return (
        employee_code,
        full_name,
        department,
        assigned_zone,
        illness,
        medical_notes,
        fitness_status,
        checked_in,
    ), None


def _compute_metrics(connection, ctx, period="all"):
    inc_where, inc_params = _scope_clause(ctx, "i")
    p_clause = _period_clause(period, "i.created_at")

    base_where = f"{inc_where} AND {p_clause}"

    sev_rows = connection.execute(
        f"SELECT LOWER(severity) AS sev, COUNT(*) AS cnt FROM incidents i WHERE {base_where} GROUP BY LOWER(severity)",
        inc_params,
    ).fetchall()
    sev_map = {r["sev"]: r["cnt"] for r in sev_rows}

    status_rows = connection.execute(
        f"SELECT LOWER(status) AS st, COUNT(*) AS cnt FROM incidents i WHERE {base_where} GROUP BY LOWER(status)",
        inc_params,
    ).fetchall()
    status_map = {r["st"]: r["cnt"] for r in status_rows}

    viol_rows = connection.execute(
        f"SELECT violation_type, COUNT(*) AS cnt FROM incidents i WHERE {base_where} GROUP BY violation_type ORDER BY cnt DESC",
        inc_params,
    ).fetchall()

    area_rows = connection.execute(
        f"SELECT area, COUNT(*) AS cnt FROM incidents i WHERE {base_where} GROUP BY area ORDER BY cnt DESC LIMIT 8",
        inc_params,
    ).fetchall()

    site_rows = connection.execute(
        f"""
        SELECT COALESCE(s.name, 'Default Site') AS name, COUNT(*) AS cnt
        FROM incidents i
        LEFT JOIN sites s ON s.id = i.site_id
        WHERE {base_where}
        GROUP BY i.site_id
        ORDER BY cnt DESC
        """,
        inc_params,
    ).fetchall()

    cam_rows = connection.execute(
        f"""
        SELECT COALESCE(c.camera_code || ' · ' || c.name, 'Camera #' || i.camera_id) AS name, COUNT(*) AS cnt
        FROM incidents i
        LEFT JOIN cameras c ON c.id = i.camera_id
        WHERE {base_where}
        GROUP BY i.camera_id
        ORDER BY cnt DESC
        """,
        inc_params,
    ).fetchall()

    sev_day_rows = connection.execute(
        f"""
        SELECT date(i.created_at, 'localtime') AS day, LOWER(i.severity) AS sev, COUNT(*) AS cnt
        FROM incidents i
        WHERE {inc_where} AND date(i.created_at, 'localtime') >= date('now', 'localtime', '-13 days')
        GROUP BY day, sev
        """,
        inc_params,
    ).fetchall()
    hour_rows = connection.execute(
        f"""
        SELECT CAST(strftime('%H', i.created_at, 'localtime') AS INTEGER) AS hr, COUNT(*) AS cnt
        FROM incidents i WHERE {base_where} GROUP BY hr
        """,
        inc_params,
    ).fetchall()
    days = [(date.today() - timedelta(days=n)).isoformat() for n in range(13, -1, -1)]
    day_sev = {d: {"critical": 0, "high": 0, "medium": 0, "low": 0} for d in days}
    for r in sev_day_rows:
        if r["day"] in day_sev and r["sev"] in day_sev[r["day"]]:
            day_sev[r["day"]][r["sev"]] = r["cnt"]
    daily_trend = [{"date": d, "count": sum(day_sev[d].values())} for d in days]
    daily_severity = [{"date": d, **day_sev[d]} for d in days]
    hour_map = {r["hr"]: r["cnt"] for r in hour_rows}
    by_hour = [{"hour": hr, "count": hour_map.get(hr, 0)} for hr in range(24)]

    alert_where, alert_params = _scope_clause(ctx)
    active_alerts = connection.execute(
        f"SELECT COUNT(*) FROM alerts WHERE {alert_where} AND status = 'active'",
        alert_params,
    ).fetchone()[0]

    total_detections = connection.execute(
        f"SELECT COUNT(*) FROM detections WHERE {alert_where}",
        alert_params,
    ).fetchone()[0]

    cam_where, cam_params = _scope_clause(ctx)
    cam_counts = connection.execute(
        f"""
        SELECT COUNT(*) AS total,
               COALESCE(SUM(CASE WHEN status = 'online' THEN 1 ELSE 0 END), 0) AS online
        FROM cameras WHERE {cam_where}
        """,
        cam_params,
    ).fetchone()

    ppe_row = connection.execute(
        f"""
        SELECT
            COALESCE(SUM(person_count), 0) AS workers_checked,
            COALESCE(SUM(helmet_ok), 0) AS helmets_ok,
            COALESCE(SUM(vest_ok), 0) AS vests_ok,
            COALESCE(SUM(gloves_ok), 0) AS gloves_ok,
            COALESCE(SUM(mask_ok), 0) AS masks_ok,
            COALESCE(SUM(compliant_count), 0) AS compliant_total
        FROM (
            SELECT person_count, helmet_ok, vest_ok, gloves_ok, mask_ok, compliant_count
            FROM ppe_logs
            WHERE {alert_where}
            ORDER BY id DESC
            LIMIT 100
        )
        """,
        alert_params,
    ).fetchone()

    workers_checked = ppe_row["workers_checked"] or 0
    if workers_checked > 0:
        compliance_rate = round((ppe_row["compliant_total"] / workers_checked) * 100.0, 1)
        helmet_rate = round((ppe_row["helmets_ok"] / workers_checked) * 100.0, 1)
        vest_rate = round((ppe_row["vests_ok"] / workers_checked) * 100.0, 1)
        gloves_rate = round((ppe_row["gloves_ok"] / workers_checked) * 100.0, 1)
        mask_rate = round((ppe_row["masks_ok"] / workers_checked) * 100.0, 1)
    else:
        compliance_rate = None
        helmet_rate = None
        vest_rate = None
        gloves_rate = None
        mask_rate = None

    _, _, workforce = _load_facility_and_workers(connection, ctx["org_id"])

    total_incidents = sum(sev_map.values())
    false_alarms = status_map.get("false_alarm", 0)
    resolved_incidents = status_map.get("resolved", 0) + status_map.get("closed", 0) + false_alarms
    open_incidents = total_incidents - resolved_incidents
    false_alarm_rate = round(false_alarms / total_incidents * 100.0, 1) if total_incidents else None

    viol_labels = {
        "ppe_helmet": "No Helmet",
        "ppe_vest": "No Safety Vest",
        "ppe_gloves": "No Gloves",
        "ppe_mask": "No Mask",
        "ppe_shoes": "No Safety Shoes",
        "zone_restricted": "Restricted Zone",
        "zone_dangerous": "Dangerous Area",
        "fire_emergency": "Fire Emergency",
        "worker_fall": "Worker Fall",
        "safety_rule_phone": "Prohibited Phone",
        "safety_rule": "Safety Rule",
    }

    return {
        "model_loaded": model is not None,
        "ppe_mode": ppe_mode,
        "period": period,
        "organization": ctx["org_name"],
        "industry": ctx["org_industry"],
        "incident_tracking": True,
        "ppe_tracking": True,
        "alerts_tracking": True,
        "zone_monitoring": True,
        "multi_tenant_isolation": True,
        "total_incidents": total_incidents,
        "critical_incidents": sev_map.get("critical", 0),
        "high_incidents": sev_map.get("high", 0),
        "medium_incidents": sev_map.get("medium", 0),
        "low_incidents": sev_map.get("low", 0),
        "open_incidents": open_incidents,
        "resolved_incidents": resolved_incidents,
        "false_alarms": false_alarms,
        "false_alarm_rate": false_alarm_rate,
        "active_alerts": active_alerts,
        "active_cameras": cam_counts["online"] or 0,
        "total_cameras": cam_counts["total"] or 0,
        "total_detections": total_detections,
        "workers_checked": workers_checked,
        "compliance_rate": compliance_rate,
        "helmet_rate": helmet_rate,
        "vest_rate": vest_rate,
        "gloves_rate": gloves_rate,
        "mask_rate": mask_rate,
        "total_workers": workforce["total_workers"],
        "registered_workers": workforce["registered_workers"],
        "workers_with_illness": workforce["illness_reported"],
        "restricted_or_leave": workforce["restricted_or_leave"],
        "charts": {
            "by_violation": [
                {
                    "key": r["violation_type"],
                    "label": viol_labels.get(r["violation_type"], r["violation_type"]),
                    "count": r["cnt"],
                }
                for r in viol_rows
            ],
            "by_severity": [
                {"key": "critical", "label": "Critical", "count": sev_map.get("critical", 0)},
                {"key": "high", "label": "High", "count": sev_map.get("high", 0)},
                {"key": "medium", "label": "Medium", "count": sev_map.get("medium", 0)},
                {"key": "low", "label": "Low", "count": sev_map.get("low", 0)},
            ],
            "by_status": [
                {"key": "open", "label": "Open", "count": status_map.get("open", 0)},
                {"key": "investigating", "label": "Investigating", "count": status_map.get("investigating", 0)},
                {"key": "action_taken", "label": "Action Taken", "count": status_map.get("action_taken", 0)},
                {"key": "resolved", "label": "Resolved", "count": status_map.get("resolved", 0)},
                {"key": "closed", "label": "Closed", "count": status_map.get("closed", 0)},
                {"key": "false_alarm", "label": "False Alarm", "count": false_alarms},
            ],
            "worker_health": [
                {"key": "fit", "label": "Fit for Duty", "count": workforce["fit_count"]},
                {"key": "restricted", "label": "Hazard Restricted", "count": workforce["restricted_count"]},
                {"key": "leave", "label": "Medical Leave", "count": workforce["leave_count"]},
            ],
            "daily_trend": daily_trend,
            "daily_severity": daily_severity,
            "by_hour": by_hour,
            "by_site": [{"name": r["name"], "count": r["cnt"]} for r in site_rows],
            "by_camera": [{"name": r["name"], "count": r["cnt"]} for r in cam_rows],
            "by_area": [{"name": r["area"], "count": r["cnt"]} for r in area_rows],
        },
    }


# ---------------- Security: login throttling, CSRF origin check, headers ---------------- #

LOGIN_MAX_FAILURES = _env_int("LOGIN_MAX_FAILURES", 5)
LOGIN_LOCKOUT_SECONDS = _env_int("LOGIN_LOCKOUT_SECONDS", 900)
_login_lock = threading.Lock()
_login_failures = {}
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _client_ip():
    return request.remote_addr or "unknown"


def _lock_remaining(keys):
    now = time.monotonic()
    with _login_lock:
        left = 0
        for key in keys:
            entry = _login_failures.get(key)
            if entry and entry["locked_until"] > now:
                left = max(left, int(entry["locked_until"] - now) + 1)
        return left


def _register_login_failure(key, limit):
    now = time.monotonic()
    with _login_lock:
        if len(_login_failures) > 10000:
            for k in [k for k, e in _login_failures.items() if e["locked_until"] < now and now - e["last"] > LOGIN_LOCKOUT_SECONDS]:
                _login_failures.pop(k, None)
        entry = _login_failures.setdefault(key, {"count": 0, "last": now, "locked_until": 0.0})
        if now - entry["last"] > LOGIN_LOCKOUT_SECONDS:
            entry["count"] = 0
        entry["count"] += 1
        entry["last"] = now
        if entry["count"] >= limit:
            entry["locked_until"] = now + LOGIN_LOCKOUT_SECONDS
            entry["count"] = 0


def _clear_login_failures(key):
    with _login_lock:
        _login_failures.pop(key, None)


@app.before_request
def _block_cross_site_writes():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("Origin")
        if origin and urlparse(origin).netloc != request.host:
            return jsonify({"error": "Cross-site request blocked"}), 403
    return None


@app.after_request
def _security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    if request.is_secure:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return resp


# ---------------- Dashboard & Auth Routes ---------------- #

@app.route("/")
def landing_page():
    return render_template("landing.html")


@app.route("/dashboard")
@app.route("/login")
def dashboard():
    return render_template("index.html")


@app.route("/api/auth/me", methods=["GET"])
def auth_me():
    connection = get_connection()
    try:
        ctx = _resolve_context(connection)
        if not ctx:
            return jsonify({"authenticated": False, "gate_verified": True, "accounts": []}), 200
        orgs = []
        if ctx["role"] == "super_admin":
            orgs = [dict(r) for r in connection.execute("SELECT id, name, industry FROM organizations ORDER BY id ASC").fetchall()]
        else:
            orgs = [dict(r) for r in connection.execute("SELECT id, name, industry FROM organizations WHERE id = ?", (ctx["org_id"],)).fetchall()]
        sites = [dict(r) for r in connection.execute("SELECT id, name, location FROM sites WHERE organization_id = ? ORDER BY id ASC", (ctx["org_id"],)).fetchall()]
        return jsonify({
            "authenticated": True,
            "gate_verified": True,
            "user": ctx,
            "organizations": orgs,
            "sites": sites,
        })
    finally:
        connection.close()


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if not username or not password or len(password) > 256 or len(username) > 100:
        return jsonify({"error": "Username and password are required"}), 400

    login_keys = [(_client_ip(), username.lower()), (_client_ip(),)]
    wait = _lock_remaining(login_keys)
    if wait:
        return jsonify({"error": f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s)."}), 429

    connection = get_connection()
    try:
        user = connection.execute(
            "SELECT id, username, password_hash, role, organization_id, site_id, full_name, active FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if user and user["active"]:
            valid = check_password_hash(user["password_hash"], password)
        else:
            check_password_hash(_DUMMY_HASH, password)  # same timing whether or not the user exists
            valid = False
        if not valid:
            _register_login_failure(login_keys[0], LOGIN_MAX_FAILURES)
            _register_login_failure(login_keys[1], LOGIN_MAX_FAILURES * 6)
            connection.execute(
                "INSERT INTO audit_logs (organization_id, user_id, username, action, details) VALUES (NULL, NULL, ?, 'LOGIN_FAILED', ?)",
                (username[:60], f"Failed sign-in from {_client_ip()}"),
            )
            connection.commit()
            return jsonify({"error": "Invalid username or password"}), 401

        _clear_login_failures(login_keys[0])
        portal = str(data.get("portal", "")).strip().lower()
        if portal == "admin":
            if user["role"] not in ("super_admin", "company_admin", "manager"):
                return jsonify({"error": "This account does not have Admin / Manager portal access."}), 403
        elif portal in ("apex", "chemcore") and user["role"] != "super_admin":
            org_row = connection.execute("SELECT name FROM organizations WHERE id = ?", (user["organization_id"],)).fetchone()
            org_name = (org_row["name"] if org_row else "").lower()
            if portal == "apex" and "apex" not in org_name:
                return jsonify({"error": "This account does not belong to Apex Polymers."}), 403
            if portal == "chemcore" and "chemcore" not in org_name:
                return jsonify({"error": "This account does not belong to ChemCore Industries."}), 403

        # default: the login ends when the browser is closed. REMEMBER_LOGIN=1 keeps it for SESSION_HOURS.
        session.permanent = os.environ.get("REMEMBER_LOGIN", "0").strip() == "1"
        session["user_id"] = user["id"]
        ctx = _resolve_context(connection)
        _log_audit(connection, ctx, "USER_LOGIN", f"User '{username}' ({user['role']}) signed in via {portal or 'dashboard'} portal from {_client_ip()}.")
        connection.commit()
        return jsonify({"success": True, "user": ctx})
    finally:
        connection.close()


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout():
    connection = get_connection()
    try:
        ctx = _resolve_context(connection)
        if ctx:
            _log_audit(connection, ctx, "USER_LOGOUT", f"User '{ctx['username']}' signed out.")
            connection.commit()
    finally:
        connection.close()
    session.clear()
    return jsonify({"success": True})


@app.route("/api/auth/change_password", methods=["POST"])
@require_auth()
def change_password(ctx):
    data = request.get_json(silent=True) or {}
    current = str(data.get("current_password", ""))
    new = str(data.get("new_password", ""))
    connection = get_connection()
    try:
        row = connection.execute("SELECT password_hash FROM users WHERE id = ?", (ctx["user_id"],)).fetchone()
        if not row or not check_password_hash(row["password_hash"], current):
            return jsonify({"error": "Current password is incorrect"}), 400
        problem = check_password_strength(new)
        if problem:
            return jsonify({"error": problem}), 400
        connection.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(new), ctx["user_id"]),
        )
        _log_audit(connection, ctx, "PASSWORD_CHANGED", f"User '{ctx['username']}' changed their password.")
        connection.commit()
        return jsonify({"success": True})
    finally:
        connection.close()


@app.route("/api/health")
def health():
    with recording_lock:
        is_recording = recording
    return jsonify({
        "status": "online",
        "project": "AI Safety Guardian",
        "version": "2.0.0",
        "camera": "browser + rtsp + 24x7",
        "model": "YOLO11n",
        "ppe_mode": ppe_mode,
        "recording": is_recording,
        "active_24x7_monitors": bg_monitors.active_count(),
    })


@app.route("/api/metrics")
@require_auth()
def get_metrics(ctx):
    period = request.args.get("period", "all").lower()
    if period not in ("all", "daily", "monthly", "yearly"):
        period = "all"
    connection = get_connection()
    try:
        return jsonify(_compute_metrics(connection, ctx, period=period))
    finally:
        connection.close()


# ---------------- Organizations, Sites & Cameras ---------------- #

@app.route("/api/organizations", methods=["GET"])
@require_auth()
def list_organizations(ctx):
    connection = get_connection()
    try:
        if ctx["role"] == "super_admin":
            orgs = [dict(r) for r in connection.execute("SELECT id, name, industry, created_at FROM organizations ORDER BY id ASC").fetchall()]
        else:
            orgs = [dict(r) for r in connection.execute("SELECT id, name, industry, created_at FROM organizations WHERE id = ?", (ctx["org_id"],)).fetchall()]
        sites = [dict(r) for r in connection.execute("SELECT id, organization_id, name, location FROM sites WHERE organization_id = ? ORDER BY id ASC", (ctx["org_id"],)).fetchall()]
        return jsonify({"organizations": orgs, "sites": sites, "active_org_id": ctx["org_id"]})
    finally:
        connection.close()


@app.route("/api/cameras", methods=["GET"])
@require_auth()
def get_cameras(ctx):
    connection = get_connection()
    try:
        return jsonify({"success": True, "cameras": _load_cameras(connection, ctx)})
    finally:
        connection.close()


def _resolve_camera_site_id(connection, ctx, data, fallback_site_id=None):
    """Resolve a free-text site_name (auto-creating it if new) or optional site_id for the org."""
    if ctx["site_id"] is not None:
        return ctx["site_id"], None

    site_name = str(data.get("site_name", "") or "").strip()
    if site_name:
        existing = connection.execute(
            "SELECT id FROM sites WHERE organization_id = ? AND LOWER(name) = LOWER(?) ORDER BY id ASC LIMIT 1",
            (ctx["org_id"], site_name),
        ).fetchone()
        if existing:
            return existing["id"], None
        cur = connection.execute(
            "INSERT INTO sites (organization_id, name, location) VALUES (?, ?, '')",
            (ctx["org_id"], site_name[:120]),
        )
        return cur.lastrowid, None

    req_site_id = data.get("site_id")
    if req_site_id:
        valid_site = connection.execute(
            "SELECT id FROM sites WHERE id = ? AND organization_id = ?",
            (int(req_site_id), ctx["org_id"]),
        ).fetchone()
        if not valid_site:
            return None, "Invalid site for your organization"
        return valid_site["id"], None

    if fallback_site_id is not None:
        return fallback_site_id, None

    row = connection.execute(
        "SELECT id FROM sites WHERE organization_id = ? ORDER BY id ASC LIMIT 1",
        (ctx["org_id"],),
    ).fetchone()
    return (row["id"] if row else 1), None


@app.route("/api/cameras", methods=["POST"])
@require_auth(ADMIN_ROLES)
def create_camera(ctx):
    data = request.get_json(silent=True) or {}
    camera_code = str(data.get("camera_code", "")).strip()
    name = str(data.get("name", "")).strip()
    area = str(data.get("area", "Production Floor")).strip() or "Production Floor"
    stream_type = str(data.get("stream_type", "browser")).strip().lower()
    stream_url = str(data.get("stream_url", "")).strip()
    if stream_url and stream_type == "browser" and stream_url.lower().startswith(("http://", "https://", "rtsp://", "rtsps://")):
        stream_type = "ip_webcam" if stream_url.lower().startswith(("http://", "https://")) else "rtsp"
    if stream_type in ("rtsp", "ip_webcam") and stream_url:
        stream_url = RemoteStreamManager.normalize_ip_webcam_url(stream_url)
    ai_enabled = 1 if data.get("ai_enabled", True) else 0
    monitor_24x7 = 1 if (data.get("monitor_24x7", False) and stream_type in ("rtsp", "ip_webcam")) else 0

    if not camera_code or not name or stream_type not in ("browser", "rtsp", "ip_webcam"):
        return jsonify({"error": "Camera ID, name, and valid stream type (browser/ip_webcam/rtsp) required"}), 400
    if monitor_24x7 and not RemoteStreamManager.validate_url(stream_url):
        return jsonify({"error": "A valid http://, https://, or rtsp:// URL is required for 24/7 monitoring"}), 400

    connection = get_connection()
    try:
        site_id, site_err = _resolve_camera_site_id(connection, ctx, data)
        if site_err:
            return jsonify({"error": site_err}), 403

        cursor = connection.execute(
            """
            INSERT INTO cameras (
                organization_id, site_id, camera_code, name, area,
                stream_type, stream_url, status, ai_enabled, monitor_24x7
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'online', ?, ?)
            """,
            (ctx["org_id"], site_id, camera_code, name, area, stream_type, stream_url, ai_enabled, monitor_24x7),
        )
        new_cam_id = cursor.lastrowid
        zone_type = str(data.get("zone_type", "safe")).strip().lower()
        if zone_type not in ("safe", "dangerous", "restricted"):
            zone_type = "safe"
        seed_default_zones(
            connection.cursor(),
            org_id=ctx["org_id"],
            site_id=site_id,
            camera_id=new_cam_id,
            zone_type=zone_type,
            zone_name=area,
        )
        _log_audit(connection, ctx, "CAMERA_ADDED", f"Added camera {camera_code} ({name}) in {area}, 24x7={monitor_24x7}.")
        connection.commit()
    finally:
        connection.close()

    bg_monitors.sync()
    connection = get_connection()
    try:
        return jsonify({"success": True, "cameras": _load_cameras(connection, ctx)}), 201
    finally:
        connection.close()


@app.route("/api/cameras/<int:camera_id>", methods=["PUT"])
@require_auth(ADMIN_ROLES)
def update_camera(ctx, camera_id):
    data = request.get_json(silent=True) or {}
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        cam = connection.execute(f"SELECT * FROM cameras WHERE id = ? AND {where}", (camera_id, *params)).fetchone()
        if not cam:
            return jsonify({"error": "Camera not found"}), 404

        camera_code = str(data.get("camera_code", cam["camera_code"])).strip() or cam["camera_code"]
        name = str(data.get("name", cam["name"])).strip() or cam["name"]
        area = str(data.get("area", cam["area"])).strip() or cam["area"]
        status = str(data.get("status", cam["status"])).strip().lower()
        if status not in ("online", "offline"):
            status = cam["status"]
        ai_enabled = 1 if data.get("ai_enabled", cam["ai_enabled"]) else 0
        stream_type = str(data.get("stream_type", cam["stream_type"])).strip().lower()
        if stream_type not in ("browser", "rtsp", "ip_webcam"):
            stream_type = cam["stream_type"]

        raw_url = data.get("stream_url")
        if raw_url is not None and str(raw_url).strip():
            stream_url = str(raw_url).strip()
            if stream_type == "browser" and stream_url.lower().startswith(("http://", "https://", "rtsp://", "rtsps://")):
                stream_type = "ip_webcam" if stream_url.lower().startswith(("http://", "https://")) else "rtsp"
        elif stream_type == "browser" and raw_url is not None and str(raw_url).strip() == "":
            stream_url = ""
        else:
            stream_url = cam["stream_url"]

        if stream_type in ("rtsp", "ip_webcam") and stream_url:
            stream_url = RemoteStreamManager.normalize_ip_webcam_url(stream_url)
            if raw_url is not None and str(raw_url).strip():
                status = "online"

        monitor_24x7 = 1 if data.get("monitor_24x7", cam["monitor_24x7"]) else 0
        if stream_type not in ("rtsp", "ip_webcam"):
            monitor_24x7 = 0
        if monitor_24x7 and not RemoteStreamManager.validate_url(stream_url):
            return jsonify({"error": "Valid http://, https://, or rtsp:// URL required for 24/7 monitoring"}), 400

        site_id, site_err = _resolve_camera_site_id(connection, ctx, data, fallback_site_id=cam["site_id"])
        if site_err:
            return jsonify({"error": site_err}), 403

        connection.execute(
            """
            UPDATE cameras
            SET camera_code = ?, site_id = ?, name = ?, area = ?, status = ?, ai_enabled = ?,
                stream_type = ?, stream_url = ?, monitor_24x7 = ?
            WHERE id = ?
            """,
            (camera_code, site_id, name, area, status, ai_enabled, stream_type, stream_url, monitor_24x7, camera_id),
        )
        connection.execute(
            "UPDATE zones SET site_id = ? WHERE camera_id = ?",
            (site_id, camera_id),
        )

        zone_type = str(data.get("zone_type", "")).strip().lower()
        if zone_type in ("safe", "dangerous", "restricted"):
            req_ppe = 1 if zone_type in ("safe", "dangerous") else 0
            existing_zone = connection.execute(
                "SELECT id FROM zones WHERE camera_id = ? ORDER BY id ASC LIMIT 1",
                (camera_id,),
            ).fetchone()
            if existing_zone:
                connection.execute(
                    "UPDATE zones SET zone_type = ?, name = ?, require_ppe = ? WHERE id = ?",
                    (zone_type, area, req_ppe, existing_zone["id"]),
                )
                connection.execute(
                    "DELETE FROM zones WHERE organization_id = ? AND camera_id = ? AND LOWER(TRIM(zone_type)) = ? AND id != ?",
                    (ctx["org_id"], camera_id, zone_type, existing_zone["id"]),
                )
            else:
                seed_default_zones(
                    connection.cursor(),
                    org_id=ctx["org_id"],
                    site_id=site_id,
                    camera_id=camera_id,
                    zone_type=zone_type,
                    zone_name=area,
                )
            cleanup_orphan_and_duplicate_zones(connection.cursor())

        _log_audit(connection, ctx, "CAMERA_UPDATED", f"Updated camera {camera_code} (status={status}, ai={ai_enabled}, 24x7={monitor_24x7}).")
        connection.commit()
    finally:
        connection.close()

    bg_monitors.sync()
    connection = get_connection()
    try:
        return jsonify({"success": True, "cameras": _load_cameras(connection, ctx)})
    finally:
        connection.close()


@app.route("/api/cameras/<int:camera_id>", methods=["DELETE"])
@require_auth(ADMIN_ROLES)
def delete_camera(ctx, camera_id):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        cam = connection.execute(f"SELECT camera_code FROM cameras WHERE id = ? AND {where}", (camera_id, *params)).fetchone()
        if not cam:
            return jsonify({"error": "Camera not found"}), 404
        connection.execute("DELETE FROM zones WHERE camera_id = ?", (camera_id,))
        connection.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))
        cleanup_orphan_and_duplicate_zones(connection.cursor())
        _log_audit(connection, ctx, "CAMERA_DELETED", f"Deleted camera {cam['camera_code']} and its associated zone(s).")
        connection.commit()
    finally:
        connection.close()

    bg_monitors.stop_camera(camera_id)
    connection = get_connection()
    try:
        return jsonify({
            "success": True,
            "cameras": _load_cameras(connection, ctx),
            "zones": _load_zones(connection, ctx["org_id"]),
        })
    finally:
        connection.close()


# ---------------- AI Frame Processing & Evidence ---------------- #

def _process_camera_frame(ctx, cam_row, raw_frame, include_metrics=True):
    """Run YOLO + PPE + Zone rules on a 640x480 frame, persist evidence/alerts, and return payload."""
    global video_writer

    raw_frame = cv2.resize(raw_frame, (FRAME_WIDTH, FRAME_HEIGHT))
    camera_id = cam_row["id"]
    site_id = cam_row["site_id"]
    camera_area = cam_row["area"]
    camera_code = cam_row["camera_code"]
    ai_enabled = bool(cam_row["ai_enabled"])

    connection = get_connection()
    try:
        connection.execute(
            "UPDATE cameras SET status = 'online', last_seen = CURRENT_TIMESTAMP WHERE id = ?",
            (camera_id,),
        )
        connection.commit()
        zones = _load_zones(connection, ctx["org_id"], camera_id=camera_id)
        f_rows = connection.execute(
            "SELECT key, value FROM facility_settings WHERE organization_id = ? AND key IN ('ppe_enabled', 'required_ppe')",
            (ctx["org_id"],),
        ).fetchall()
        f_map = {r["key"]: r["value"] for r in f_rows}
    finally:
        connection.close()

    org_ppe_enabled = f_map.get("ppe_enabled", "1") != "0"
    eff_ppe_mode = ppe_runtime_mode if org_ppe_enabled else "off"
    eff_required_ppe = _parse_required_ppe(f_map.get("required_ppe")) if f_map.get("required_ppe") else REQUIRED_PPE

    if not ai_enabled:
        ok, buf = cv2.imencode(".jpg", raw_frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        encoded_raw = base64.b64encode(buf.tobytes()).decode("utf-8") if ok else ""
        return {
            "success": True,
            "ai_paused": True,
            "image": encoded_raw,
            "detections": [],
            "detection_count": 0,
            "workers": [],
            "violations": [],
            "ppe_summary": {"person_count": 0, "helmet_ok": 0, "vest_ok": 0, "compliant_count": 0, "compliance_rate": None},
            "new_events_logged": 0,
        }, 200

    # Worker register: read ID-badge QR codes and log who is in the plant (never breaks detection)
    try:
        attendance_scan_frame(ctx, cam_row, raw_frame)
    except Exception as exc:
        print("Attendance scan failed:", exc)

    if not _inference_slots.acquire(timeout=2.0):
        return {"error": "AI is busy, frame skipped", "busy": True}, 503
    try:
      with model_lock:
        results = model.predict(source=raw_frame, conf=PERSON_CONF, iou=0.45, imgsz=DETECT_IMGSZ, verbose=False)
        ppe_boxes = None
        if ppe_model is not None:
            ppe_boxes = detect_ppe(
                ppe_model, raw_frame, results, conf=PPE_CONF, imgsz=PPE_IMGSZ,
                crop_imgsz=PPE_CROP_IMGSZ, use_crops=PPE_PERSON_CROPS, max_crops=PPE_MAX_CROPS,
            )
    finally:
        _inference_slots.release()

    annotated_frame, detections, workers, violations, ppe_summary = evaluate_frame(
        raw_frame, results, zones, ppe_model_boxes=ppe_boxes,
        ppe_mode=eff_ppe_mode, required_ppe=eff_required_ppe,
        stabilizer=ppe_stabilizer, camera_id=camera_id,
    )
    if COLLECT_FRAMES_EVERY > 0 and workers:
        _maybe_collect_frame(camera_id, raw_frame)

    with recording_lock:
        if recording and video_writer is not None:
            video_writer.write(annotated_frame)

    success, buffer = cv2.imencode(".jpg", annotated_frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
    if not success:
        return {"error": "Frame encoding failed"}, 500
    encoded_image = base64.b64encode(buffer.tobytes()).decode("utf-8")

    new_events_logged = 0
    pending_notices = []
    now_mono = time.monotonic()
    with _telemetry_lock:
        should_log_telemetry = (now_mono - _last_telemetry_at.get(camera_id, 0.0)) >= 5.0
        if should_log_telemetry:
            _last_telemetry_at[camera_id] = now_mono

    connection = get_connection()
    try:
        if detections and should_log_telemetry:
            connection.executemany(
                "INSERT INTO detections (organization_id, site_id, camera_id, object_name, confidence) VALUES (?, ?, ?, ?, ?)",
                [(ctx["org_id"], site_id, camera_id, d["class"], d["confidence"]) for d in detections],
            )

        if ppe_summary["person_count"] > 0 and ppe_summary.get("ppe_checked", True) and should_log_telemetry:
            connection.execute(
                """
                INSERT INTO ppe_logs (
                    organization_id, site_id, camera_id, person_count,
                    helmet_ok, vest_ok, gloves_ok, mask_ok, compliant_count
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ctx["org_id"],
                    site_id,
                    camera_id,
                    ppe_summary["person_count"],
                    ppe_summary["helmet_ok"],
                    ppe_summary["vest_ok"],
                    ppe_summary.get("gloves_ok", 0),
                    ppe_summary.get("mask_ok", 0),
                    ppe_summary["compliant_count"],
                ),
            )

        seen_in_frame = set()
        for v in violations:
            dedup_key = (v["rule"], v["zone"])
            if dedup_key in seen_in_frame:
                continue
            seen_in_frame.add(dedup_key)

            if not violation_confirmer.hit(
                (ctx["org_id"], camera_id, v["rule"], v["zone"]), fire=(v["rule"] == "FIRE_EMERGENCY")
            ):
                continue

            siren.sustain(ctx["org_id"], v["rule"])  # alarm keeps sounding while this problem is on camera

            if violation_tracker.should_log(ctx["org_id"], camera_id, v["rule"], v["zone"]):
                cur = connection.execute(
                    """
                    INSERT INTO incidents (
                        organization_id, site_id, camera_id, area, violation_type,
                        title, description, severity, status, confidence
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
                    """,
                    (
                        ctx["org_id"],
                        site_id,
                        camera_id,
                        v.get("zone") or camera_area,
                        v["alert_type"],
                        v["title"],
                        v["message"],
                        v["severity"],
                        v.get("confidence", 0.0),
                    ),
                )
                inc_id = cur.lastrowid
                inc_code = f"INC-{inc_id:04d}"
                connection.execute(
                    "UPDATE incidents SET incident_code = ? WHERE id = ?",
                    (inc_code, inc_id),
                )

                raw_rel = f"{inc_code}_raw.jpg"
                ann_rel = f"{inc_code}_annotated.jpg"
                cv2.imwrite(str(EVIDENCE_DIR / raw_rel), raw_frame)
                cv2.imwrite(str(EVIDENCE_DIR / ann_rel), annotated_frame)
                connection.execute(
                    """
                    INSERT INTO incident_evidence (
                        incident_id, organization_id, raw_image_path, annotated_image_path, confidence
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (inc_id, ctx["org_id"], raw_rel, ann_rel, v.get("confidence", 0.0)),
                )

                connection.execute(
                    """
                    INSERT INTO alerts (
                        organization_id, site_id, camera_id, incident_id,
                        message, alert_type, severity, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
                    """,
                    (
                        ctx["org_id"],
                        site_id,
                        camera_id,
                        inc_id,
                        f"[{camera_code}] {v['message']}",
                        v["alert_type"],
                        v["severity"],
                    ),
                )
                new_events_logged += 1
                pending_notices.append({
                    "organization": ctx["org_name"],
                    "org_id": ctx["org_id"],
                    "camera": camera_code,
                    "camera_id": camera_id,
                    "rule": v["rule"],
                    "zone": v.get("zone") or camera_area,
                    "severity": v["severity"],
                    "title": v["title"],
                    "message": v["message"],
                    "incident": inc_code,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                })

        connection.commit()
        metrics = _compute_metrics(connection, ctx) if include_metrics else None
    finally:
        connection.close()

    for notice in pending_notices:
        notify_async(notice)
        siren.trigger(notice)

    return {
        "success": True,
        "image": encoded_image,
        "detections": detections,
        "detection_count": len(detections),
        "workers": workers,
        "violations": violations,
        "ppe_summary": ppe_summary,
        "new_events_logged": new_events_logged,
        "metrics": metrics,
    }, 200


@app.route("/api/process_frame", methods=["POST"])
@require_auth(OFFICER_ROLES)
def process_frame(ctx):
    try:
        data = request.get_json(silent=True)
        if not data or "image" not in data:
            return jsonify({"error": "No camera frame received"}), 400

        image_data = data["image"]
        if "," in image_data:
            image_data = image_data.split(",", 1)[1]

        image_bytes = base64.b64decode(image_data, validate=True)
        np_array = np.frombuffer(image_bytes, dtype=np.uint8)
        raw_frame = cv2.imdecode(np_array, cv2.IMREAD_COLOR)
        if raw_frame is None:
            return jsonify({"error": "Invalid camera frame"}), 400

        connection = get_connection()
        try:
            cam_where, cam_params = _scope_clause(ctx)
            req_cam_id = data.get("camera_id")
            if req_cam_id:
                cam_row = connection.execute(
                    f"SELECT * FROM cameras WHERE id = ? AND {cam_where}",
                    (int(req_cam_id), *cam_params),
                ).fetchone()
            else:
                cam_row = connection.execute(
                    f"SELECT * FROM cameras WHERE {cam_where} ORDER BY id ASC LIMIT 1",
                    cam_params,
                ).fetchone()
            if not cam_row:
                return jsonify({"error": "Camera not found for your site/company"}), 404
        finally:
            connection.close()

        payload, status = _process_camera_frame(ctx, cam_row, raw_frame)
        return jsonify(payload), status

    except Exception as error:
        print("Frame processing error:", error)
        return jsonify({"error": "Frame processing failed"}), 500


@app.route("/api/cameras/<int:camera_id>/pull_frame", methods=["POST"])
@require_auth(OFFICER_ROLES)
def pull_remote_camera_frame(ctx, camera_id):
    """Grab live frame from an IP / Mobile IP Webcam URL and run AI detection."""
    connection = get_connection()
    try:
        cam_where, cam_params = _scope_clause(ctx)
        cam_row = connection.execute(
            f"SELECT * FROM cameras WHERE id = ? AND {cam_where}",
            (camera_id, *cam_params),
        ).fetchone()
        if not cam_row:
            return jsonify({"error": "Camera not found for your site/company"}), 404
        if not cam_row["stream_url"]:
            return jsonify({"error": "Camera has no stream URL configured"}), 400
    finally:
        connection.close()

    frame, err = remote_streams.grab_frame(camera_id, cam_row["stream_url"])
    if frame is None:
        connection = get_connection()
        try:
            connection.execute("UPDATE cameras SET status = 'offline' WHERE id = ?", (camera_id,))
            connection.commit()
        finally:
            connection.close()
        return jsonify({"error": err or "Could not reach camera stream"}), 502

    payload, status = _process_camera_frame(ctx, cam_row, frame)
    return jsonify(payload), status


@app.route("/api/cameras/<int:camera_id>/latest_frame", methods=["GET"])
@require_auth()
def get_latest_camera_frame(ctx, camera_id):
    """Return latest frame processed by 24/7 background worker without running duplicate inference."""
    connection = get_connection()
    try:
        cam_where, cam_params = _scope_clause(ctx)
        cam_row = connection.execute(
            f"SELECT id, monitor_24x7, ai_enabled FROM cameras WHERE id = ? AND {cam_where}",
            (camera_id, *cam_params),
        ).fetchone()
        if not cam_row:
            return jsonify({"error": "Camera not found for your site/company"}), 404
    finally:
        connection.close()

    latest = bg_monitors.get_latest(camera_id)
    if latest and latest.get("payload"):
        return jsonify(latest["payload"]), 200
    if latest and latest.get("error"):
        return jsonify({"error": latest["error"], "background_24x7": True}), 502
    return jsonify({"error": "Waiting for first 24/7 frame…", "background_24x7": bool(cam_row["monitor_24x7"])}), 202


@app.route("/api/cameras/<int:camera_id>/snapshot", methods=["GET"])
@require_auth()
def camera_snapshot(ctx, camera_id):
    """Raw 640x480 frame from an IP Webcam / RTSP camera (no AI), used as the zone-editor backdrop."""
    connection = get_connection()
    try:
        cam_where, cam_params = _scope_clause(ctx)
        cam_row = connection.execute(
            f"SELECT id, stream_type, stream_url FROM cameras WHERE id = ? AND {cam_where}",
            (camera_id, *cam_params),
        ).fetchone()
    finally:
        connection.close()
    if not cam_row:
        return jsonify({"error": "Camera not found for your site/company"}), 404
    if cam_row["stream_type"] not in ("rtsp", "ip_webcam") or not cam_row["stream_url"]:
        return jsonify({"error": "This camera has no IP Webcam URL. Use 'Set IP Webcam' in Cameras & Sites first."}), 400

    frame, err = remote_streams.grab_frame(camera_id, cam_row["stream_url"])
    if frame is None:
        return jsonify({"error": err or "Could not reach camera stream"}), 502
    frame = cv2.resize(frame, (FRAME_WIDTH, FRAME_HEIGHT))
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        return jsonify({"error": "Frame encoding failed"}), 500
    return Response(buf.tobytes(), mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.route("/api/mobile_camera/scan", methods=["POST"])
@require_auth(ADMIN_ROLES)
def scan_mobile_cameras(ctx):
    """Auto-discover any Android/iOS mobile camera stream on the local Wi-Fi/hotspot."""
    found = discover_mobile_cameras()
    return jsonify({"success": True, "cameras": found})


@app.route("/api/mobile_camera/connect", methods=["POST"])
@require_auth(ADMIN_ROLES)
def connect_mobile_camera(ctx):
    """Connect any IP Webcam / mobile camera URL to an existing zone camera or 24/7 inspector."""
    data = request.get_json(silent=True) or {}
    url = str(data.get("stream_url", "")).strip()
    area = str(data.get("area", "")).strip()
    target_cam_id = data.get("camera_id")

    if not url:
        found = discover_mobile_cameras()
        if not found:
            return jsonify({"error": "No mobile camera found on Wi-Fi. Start IP Webcam or DroidCam on your phone, or enter its URL."}), 404
        url = found[0]["url"]

    if not RemoteStreamManager.validate_url(url):
        return jsonify({"error": "Invalid URL (must start with http://, https://, or rtsp://)"}), 400

    connection = get_connection()
    try:
        if target_cam_id and str(target_cam_id).isdigit():
            where, params = _scope_clause(ctx)
            cam = connection.execute(
                f"SELECT id, area FROM cameras WHERE id = ? AND {where}",
                (int(target_cam_id), *params),
            ).fetchone()
            if not cam:
                return jsonify({"error": "Selected camera not found for your company"}), 404
            cam_id = cam["id"]
            connection.execute(
                """
                UPDATE cameras
                SET stream_type = 'rtsp', stream_url = ?, ai_enabled = 1, monitor_24x7 = 1, status = 'online'
                WHERE id = ?
                """,
                (url, cam_id),
            )
            _log_audit(connection, ctx, "MOBILE_24X7_CONNECTED", f"Assigned IP Webcam ({url}) to camera #{cam_id}.")
            connection.commit()
            connection.close()
            bg_monitors.sync()
        else:
            connection.close()
            cam_id = _upsert_24x7_mobile_camera(ctx["org_id"], ctx["site_id"], url, area=area or "Production Floor")
            connection = get_connection()
            _log_audit(connection, ctx, "MOBILE_24X7_CONNECTED", f"Connected 24/7 mobile camera ({url}).")
            connection.commit()
            connection.close()
    except Exception:
        connection.close()
        raise

    connection = get_connection()
    try:
        return jsonify({"success": True, "camera_id": cam_id, "stream_url": _mask_stream_url(url), "cameras": _load_cameras(connection, ctx)})
    finally:
        connection.close()


@app.route("/api/evidence/<int:incident_id>/<kind>", methods=["GET"])
@require_auth()
def get_incident_evidence(ctx, incident_id, kind):
    if kind not in ("raw", "annotated"):
        return jsonify({"error": "Invalid evidence type"}), 400
    connection = get_connection()
    try:
        row = connection.execute(
            """
            SELECT raw_image_path, annotated_image_path
            FROM incident_evidence
            WHERE incident_id = ? AND organization_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (incident_id, ctx["org_id"]),
        ).fetchone()
        if not row:
            return jsonify({"error": "Evidence not found"}), 404
        rel = row["raw_image_path"] if kind == "raw" else row["annotated_image_path"]
        img_path = EVIDENCE_DIR / rel
        if not rel or not img_path.exists():
            return jsonify({"error": "Evidence file missing"}), 404
        return send_file(img_path, mimetype="image/jpeg")
    finally:
        connection.close()


# ---------------- Detections, Incidents & Corrective Actions ---------------- #

@app.route("/api/detections", methods=["GET"])
@require_auth()
def get_detections(ctx):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        rows = connection.execute(
            f"""
            SELECT id, object_name, confidence, detected_at
            FROM detections
            WHERE {where}
            ORDER BY id DESC
            LIMIT 50
            """,
            params,
        ).fetchall()
        return jsonify({
            "success": True,
            "total": len(rows),
            "detections": [dict(row) for row in rows],
        })
    finally:
        connection.close()


@app.route("/api/incidents", methods=["GET"])
@require_auth()
def get_incidents(ctx):
    status_filter = request.args.get("status", "").lower()
    severity_filter = request.args.get("severity", "").lower()
    violation_filter = request.args.get("violation_type", "")
    camera_filter = request.args.get("camera_id", "")
    site_filter = request.args.get("site_id", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")

    where, params = _scope_clause(ctx, "i")
    clauses = [where]

    if status_filter in ("open", "investigating", "action_taken", "resolved", "closed", "false_alarm"):
        clauses.append("LOWER(i.status) = ?")
        params.append(status_filter)
    if severity_filter in ("critical", "high", "medium", "low"):
        clauses.append("LOWER(i.severity) = ?")
        params.append(severity_filter)
    if violation_filter:
        clauses.append("i.violation_type = ?")
        params.append(violation_filter)
    if camera_filter and camera_filter.isdigit():
        clauses.append("i.camera_id = ?")
        params.append(int(camera_filter))
    if site_filter and site_filter.isdigit():
        clauses.append("i.site_id = ?")
        params.append(int(site_filter))
    if date_from:
        clauses.append("date(i.created_at) >= date(?)")
        params.append(date_from)
    if date_to:
        clauses.append("date(i.created_at) <= date(?)")
        params.append(date_to)

    connection = get_connection()
    try:
        rows = connection.execute(
            f"""
            SELECT i.id,
                   COALESCE(NULLIF(i.incident_code, ''), printf('INC-%04d', i.id)) AS incident_code,
                   i.organization_id, i.site_id, i.camera_id, i.area, i.violation_type,
                   i.title, i.description, i.severity, i.status, i.confidence, i.created_at,
                   COALESCE(NULLIF(i.worker_label, ''), 'Frame Worker') AS worker_label,
                   COALESCE(i.assigned_to, '') AS assigned_to,
                   COALESCE(i.acknowledged_by, '') AS acknowledged_by,
                   COALESCE(i.investigation_notes, '') AS investigation_notes,
                   COALESCE(i.closure_approved_by, '') AS closure_approved_by,
                   s.name AS site_name,
                   c.camera_code, c.name AS camera_name,
                   o.name AS company_name,
                   EXISTS(SELECT 1 FROM incident_evidence e WHERE e.incident_id = i.id) AS has_evidence,
                   (SELECT COUNT(*) FROM corrective_actions ca WHERE ca.incident_id = i.id) AS action_count
            FROM incidents i
            LEFT JOIN sites s ON s.id = i.site_id
            LEFT JOIN cameras c ON c.id = i.camera_id
            LEFT JOIN organizations o ON o.id = i.organization_id
            WHERE {' AND '.join(clauses)}
            ORDER BY i.id DESC
            LIMIT 100
            """,
            params,
        ).fetchall()

        open_where, open_params = _scope_clause(ctx)
        open_count = connection.execute(
            f"SELECT COUNT(*) FROM incidents WHERE {open_where} AND status NOT IN ('resolved', 'closed', 'false_alarm')",
            open_params,
        ).fetchone()[0]
        return jsonify({
            "success": True,
            "open_count": open_count,
            "incidents": [dict(row) for row in rows],
        })
    finally:
        connection.close()


@app.route("/api/incidents/<int:incident_id>", methods=["GET"])
@require_auth()
def get_incident_detail(ctx, incident_id):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx, "i")
        row = connection.execute(
            f"""
            SELECT i.*, COALESCE(NULLIF(i.incident_code, ''), printf('INC-%04d', i.id)) AS incident_code,
                   s.name AS site_name, c.camera_code, c.name AS camera_name, o.name AS company_name
            FROM incidents i
            LEFT JOIN sites s ON s.id = i.site_id
            LEFT JOIN cameras c ON c.id = i.camera_id
            LEFT JOIN organizations o ON o.id = i.organization_id
            WHERE i.id = ? AND {where}
            """,
            (incident_id, *params),
        ).fetchone()
        if not row:
            return jsonify({"error": "Incident not found"}), 404

        ev = connection.execute(
            "SELECT raw_image_path, annotated_image_path, confidence, created_at FROM incident_evidence WHERE incident_id = ? ORDER BY id DESC LIMIT 1",
            (incident_id,),
        ).fetchone()
        actions = connection.execute(
            "SELECT * FROM corrective_actions WHERE incident_id = ? ORDER BY id DESC",
            (incident_id,),
        ).fetchall()

        return jsonify({
            "incident": dict(row),
            "evidence": dict(ev) if ev else None,
            "actions": [dict(a) for a in actions],
        })
    finally:
        connection.close()


@app.route("/api/incidents/<int:incident_id>/status", methods=["POST"])
@require_auth(OFFICER_ROLES)
def update_incident_status(ctx, incident_id):
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status", "")).strip().lower()
    if new_status not in ("open", "investigating", "action_taken", "resolved", "closed", "false_alarm"):
        return jsonify({"error": "Invalid incident status"}), 400

    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        cursor = connection.execute(
            f"UPDATE incidents SET status = ? WHERE id = ? AND {where}",
            (new_status, incident_id, *params),
        )
        if cursor.rowcount == 0:
            return jsonify({"error": "Incident not found"}), 404
        _log_audit(connection, ctx, "INCIDENT_STATUS_CHANGED", f"Incident #{incident_id} moved to '{new_status}'.")
        connection.commit()
        return jsonify({"success": True, "id": incident_id, "status": new_status})
    finally:
        connection.close()


@app.route("/api/incidents/<int:incident_id>/actions", methods=["POST"])
@require_auth(OFFICER_ROLES)
def add_corrective_action(ctx, incident_id):
    data = request.get_json(silent=True) or {}
    action_description = str(data.get("action_description", "")).strip()
    responsible_person = str(data.get("responsible_person", "")).strip() or ctx["full_name"]
    assigned_date = str(data.get("assigned_date", "")).strip()
    completion_date = str(data.get("completion_date", "")).strip()
    remarks = str(data.get("remarks", "")).strip()
    verification_status = str(data.get("verification_status", "pending")).strip().lower()
    if verification_status not in ("pending", "verified"):
        verification_status = "pending"
    new_status = str(data.get("incident_status", "")).strip().lower()

    if not action_description:
        return jsonify({"error": "Action description is required"}), 400

    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        inc = connection.execute(f"SELECT id FROM incidents WHERE id = ? AND {where}", (incident_id, *params)).fetchone()
        if not inc:
            return jsonify({"error": "Incident not found"}), 404

        connection.execute(
            """
            INSERT INTO corrective_actions (
                incident_id, organization_id, action_description, responsible_person,
                assigned_date, completion_date, remarks, verification_status, created_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident_id,
                ctx["org_id"],
                action_description,
                responsible_person,
                assigned_date,
                completion_date,
                remarks,
                verification_status,
                ctx["username"],
            ),
        )
        if new_status in ("open", "investigating", "action_taken", "resolved", "closed", "false_alarm"):
            connection.execute("UPDATE incidents SET status = ? WHERE id = ?", (new_status, incident_id))
        else:
            connection.execute(
                "UPDATE incidents SET status = CASE WHEN status = 'open' THEN 'action_taken' ELSE status END WHERE id = ?",
                (incident_id,),
            )

        _log_audit(connection, ctx, "CORRECTIVE_ACTION_ADDED", f"Added corrective action to Incident #{incident_id}: {action_description[:80]}")
        connection.commit()
        return jsonify({"success": True}), 201
    finally:
        connection.close()


@app.route("/api/incidents/<int:incident_id>/resolve", methods=["POST"])
@require_auth(OFFICER_ROLES)
def resolve_incident(ctx, incident_id):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        cursor = connection.execute(
            f"UPDATE incidents SET status = 'resolved' WHERE id = ? AND {where}",
            (incident_id, *params),
        )
        if cursor.rowcount == 0:
            return jsonify({"error": "Incident not found"}), 404
        _log_audit(connection, ctx, "INCIDENT_RESOLVED", f"Resolved Incident #{incident_id}.")
        connection.commit()
        return jsonify({"success": True, "id": incident_id, "status": "resolved"})
    finally:
        connection.close()


@app.route("/api/incidents/clear", methods=["POST"])
@require_auth(OFFICER_ROLES)
def clear_incidents(ctx):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        connection.execute(
            f"UPDATE incidents SET status = 'resolved' WHERE {where} AND status NOT IN ('resolved', 'closed', 'false_alarm')",
            params,
        )
        _log_audit(connection, ctx, "INCIDENTS_BULK_RESOLVED", "Marked all open organization incidents as resolved.")
        connection.commit()
        return jsonify({"success": True})
    finally:
        connection.close()


# ---------------- Alerts ---------------- #

@app.route("/api/alarm_state", methods=["GET"])
@require_auth()
def alarm_state(ctx):
    """Polled every second by the dashboard: which continuous alarm should be sounding right now."""
    scope = None if ctx["role"] == "super_admin" else ctx["org_id"]
    if request.headers.get("X-Sound-Listener") == "1":
        siren.note_listener(scope)
    return jsonify({"success": True, "kind": siren.active_kind(scope)})


@app.route("/api/alerts", methods=["GET"])
@require_auth()
def get_alerts(ctx):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        rows = connection.execute(
            f"""
            SELECT id, incident_id, message, alert_type, severity, status, created_at
            FROM alerts
            WHERE {where}
            ORDER BY id DESC
            LIMIT 50
            """,
            params,
        ).fetchall()
        active_count = connection.execute(
            f"SELECT COUNT(*) FROM alerts WHERE {where} AND status = 'active'",
            params,
        ).fetchone()[0]
        return jsonify({
            "success": True,
            "active_count": active_count,
            "alerts": [dict(row) for row in rows],
        })
    finally:
        connection.close()


@app.route("/api/alerts/<int:alert_id>/acknowledge", methods=["POST"])
@require_auth(OFFICER_ROLES)
def acknowledge_alert(ctx, alert_id):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        cursor = connection.execute(
            f"UPDATE alerts SET status = 'acknowledged' WHERE id = ? AND {where}",
            (alert_id, *params),
        )
        if cursor.rowcount == 0:
            return jsonify({"error": "Alert not found"}), 404
        connection.commit()
        return jsonify({"success": True, "id": alert_id, "status": "acknowledged"})
    finally:
        connection.close()


@app.route("/api/alerts/acknowledge_all", methods=["POST"])
@require_auth(OFFICER_ROLES)
def acknowledge_all_alerts(ctx):
    connection = get_connection()
    try:
        where, params = _scope_clause(ctx)
        connection.execute(
            f"UPDATE alerts SET status = 'acknowledged' WHERE {where} AND status = 'active'",
            params,
        )
        connection.commit()
        return jsonify({"success": True})
    finally:
        connection.close()


# ---------------- Safety Zones ---------------- #

@app.route("/api/zones", methods=["GET"])
@require_auth()
def get_zones(ctx):
    cam_id = request.args.get("camera_id")
    camera_id = int(cam_id) if (cam_id and cam_id.isdigit()) else None
    connection = get_connection()
    try:
        return jsonify({"success": True, "zones": _load_zones(connection, ctx["org_id"], camera_id=camera_id)})
    finally:
        connection.close()


@app.route("/api/zones/<int:zone_id>", methods=["PUT"])
@require_auth(ADMIN_ROLES)
def update_zone(ctx, zone_id):
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    zone_type = str(data.get("zone_type", "")).strip().lower()
    if not name or zone_type not in ("safe", "dangerous", "restricted"):
        return jsonify({"error": "Valid zone name and zone_type required"}), 400

    try:
        x1 = int(data.get("x1", 0))
        y1 = int(data.get("y1", 0))
        x2 = int(data.get("x2", FRAME_WIDTH))
        y2 = int(data.get("y2", FRAME_HEIGHT))
    except (TypeError, ValueError):
        return jsonify({"error": "Zone coordinates must be integers"}), 400

    max_w = max(FRAME_WIDTH, 1920)
    max_h = max(FRAME_HEIGHT, 1080)
    x1 = max(0, min(x1, max_w - 20))
    y1 = max(0, min(y1, max_h - 20))
    x2 = max(x1 + 20, min(x2, max_w))
    y2 = max(y1 + 20, min(y2, max_h))
    enabled = 1 if data.get("enabled", True) else 0
    require_ppe = 1 if data.get("require_ppe", True) else 0
    new_camera_id = data.get("camera_id")
    filter_cam_id = request.args.get("camera_id")
    filter_cid = int(filter_cam_id) if (filter_cam_id and filter_cam_id.isdigit()) else None

    connection = get_connection()
    try:
        current_zone = connection.execute(
            "SELECT id, camera_id FROM zones WHERE id = ? AND organization_id = ?",
            (zone_id, ctx["org_id"]),
        ).fetchone()
        if not current_zone:
            return jsonify({"error": "Zone not found"}), 404

        target_cam_id = int(new_camera_id) if (new_camera_id and str(new_camera_id).isdigit()) else current_zone["camera_id"]
        if new_camera_id and str(new_camera_id).isdigit():
            cam_check = connection.execute(
                "SELECT id FROM cameras WHERE id = ? AND organization_id = ?",
                (target_cam_id, ctx["org_id"]),
            ).fetchone()
            if not cam_check:
                return jsonify({"error": "Invalid camera for your organization"}), 400

        dup = connection.execute(
            """
            SELECT id, name FROM zones
            WHERE organization_id = ? AND camera_id = ? AND LOWER(TRIM(zone_type)) = ? AND id != ?
            LIMIT 1
            """,
            (ctx["org_id"], target_cam_id, zone_type, zone_id),
        ).fetchone()
        if dup:
            return jsonify({"error": f"A {zone_type} zone ('{dup['name']}') already exists for this camera. Edit or delete it instead of duplicating."}), 409

        cursor = connection.execute(
            """
            UPDATE zones
            SET name = ?, zone_type = ?, camera_id = ?, x1 = ?, y1 = ?, x2 = ?, y2 = ?, enabled = ?, require_ppe = ?
            WHERE id = ? AND organization_id = ?
            """,
            (name, zone_type, target_cam_id, x1, y1, x2, y2, enabled, require_ppe, zone_id, ctx["org_id"]),
        )
        if cursor.rowcount == 0:
            return jsonify({"error": "Zone not found"}), 404
        cleanup_orphan_and_duplicate_zones(connection.cursor())
        _log_audit(connection, ctx, "ZONE_UPDATED", f"Updated zone '{name}' ({zone_type}) bounds ({x1},{y1})-({x2},{y2}).")
        connection.commit()
        return jsonify({"success": True, "zones": _load_zones(connection, ctx["org_id"], camera_id=filter_cid)})
    finally:
        connection.close()


@app.route("/api/zones/<int:zone_id>", methods=["DELETE"])
@require_auth(ADMIN_ROLES)
def delete_zone(ctx, zone_id):
    filter_cam_id = request.args.get("camera_id")
    filter_cid = int(filter_cam_id) if (filter_cam_id and filter_cam_id.isdigit()) else None
    connection = get_connection()
    try:
        z = connection.execute(
            "SELECT id, name, zone_type FROM zones WHERE id = ? AND organization_id = ?",
            (zone_id, ctx["org_id"]),
        ).fetchone()
        if not z:
            return jsonify({"error": "Zone not found"}), 404
        connection.execute("DELETE FROM zones WHERE id = ? AND organization_id = ?", (zone_id, ctx["org_id"]))
        _log_audit(connection, ctx, "ZONE_DELETED", f"Deleted zone '{z['name']}' ({z['zone_type']}).")
        connection.commit()
        return jsonify({"success": True, "zones": _load_zones(connection, ctx["org_id"], camera_id=filter_cid)})
    finally:
        connection.close()


@app.route("/api/zones/reset", methods=["POST"])
@require_auth(ADMIN_ROLES)
def reset_zones(ctx):
    data = request.get_json(silent=True) or {}
    req_cam_id = data.get("camera_id")
    connection = get_connection()
    try:
        cams = connection.execute(
            "SELECT id, site_id, camera_code, area FROM cameras WHERE organization_id = ? ORDER BY id ASC",
            (ctx["org_id"],),
        ).fetchall()
        if req_cam_id and str(req_cam_id).isdigit():
            cams = [c for c in cams if c["id"] == int(req_cam_id)]

        for cam in cams:
            code_u = cam["camera_code"].upper()
            area_u = cam["area"].upper()
            if "DANGER" in code_u or "DANGER" in area_u:
                ztype = "dangerous"
            elif "RESTRICT" in code_u or "RESTRICT" in area_u:
                ztype = "restricted"
            else:
                ztype = "safe"
            seed_default_zones(
                connection.cursor(),
                org_id=ctx["org_id"],
                site_id=cam["site_id"],
                camera_id=cam["id"],
                zone_type=ztype,
                zone_name=cam["area"],
                force_reset=True,
            )

        cleanup_orphan_and_duplicate_zones(connection.cursor())
        _log_audit(connection, ctx, "ZONES_RESET", "Restored default safety zones per camera.")
        connection.commit()
        filter_cid = int(req_cam_id) if (req_cam_id and str(req_cam_id).isdigit()) else None
        return jsonify({"success": True, "zones": _load_zones(connection, ctx["org_id"], camera_id=filter_cid)})
    finally:
        connection.close()


# ---------------- System Settings & Worker Registry ---------------- #

@app.route("/api/ui_settings", methods=["GET", "PUT"])
@require_auth()
def ui_settings(ctx):
    uid = ctx["user_id"]
    allowed_keys = {
        "sound_on", "sound_volume", "facing", "device_id", "monitoring", "cams_on", "last_view", "active_org_id", "active_view",
        "active_period", "live_camera_id", "zone_camera_id", "wall_cols", "wall_cam_on", "theme_mode",
    }
    connection = get_connection()
    try:
        if request.method == "PUT":
            data = request.get_json(silent=True) or {}
            items = []
            for k, v in data.items():
                if k in allowed_keys:
                    val = json.dumps(v) if isinstance(v, (list, dict, bool)) else ("" if v is None else str(v))
                    items.append((uid, k, val))
            if items:
                connection.executemany(
                    """
                    INSERT INTO user_preferences (user_id, key, value, updated_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
                    """,
                    items,
                )
                connection.commit()
        rows = connection.execute(
            "SELECT key, value FROM user_preferences WHERE user_id = ?",
            (uid,),
        ).fetchall()
        prefs = {r["key"]: r["value"] for r in rows}
        return jsonify({"success": True, "preferences": prefs})
    finally:
        connection.close()


@app.route("/api/settings", methods=["GET"])
@require_auth()
def get_settings(ctx):
    connection = get_connection()
    try:
        facility, workers, summary = _load_facility_and_workers(connection, ctx["org_id"])
        if ctx["role"] in ADMIN_ROLES:
            if workers:
                _log_audit(connection, ctx, "MEDICAL_DATA_VIEWED", f"Viewed worker health records ({len(workers)} workers).")
                connection.commit()
        else:
            hidden = ("illness", "medical_notes")
            workers = [{k: v for k, v in w.items() if k not in hidden} for w in workers]
        return jsonify({
            "success": True,
            "facility": facility,
            "workers": workers,
            "summary": summary,
        })
    finally:
        connection.close()


@app.route("/api/settings/facility", methods=["PUT"])
@require_auth(ADMIN_ROLES)
def update_facility_settings(ctx):
    data = request.get_json(silent=True) or {}
    try:
        total_workers = int(data.get("total_workers", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "Total workers must be a whole number"}), 400
    if total_workers < 0:
        return jsonify({"error": "Total workers cannot be negative"}), 400

    updates = [
        (ctx["org_id"], "industry_type", str(data.get("industry_type", "Chemical Industry")).strip() or "Chemical Industry"),
        (ctx["org_id"], "facility_name", str(data.get("facility_name", "")).strip() or "Chemical Processing Plant"),
        (ctx["org_id"], "total_workers", str(total_workers)),
        (ctx["org_id"], "shift_name", str(data.get("shift_name", "")).strip() or "Day Shift"),
        (ctx["org_id"], "emergency_contact", str(data.get("emergency_contact", "")).strip() or "Plant Safety Control"),
    ]
    if "ppe_enabled" in data:
        updates.append((ctx["org_id"], "ppe_enabled", "1" if data.get("ppe_enabled") else "0"))
    if "required_ppe" in data:
        req_str = ",".join(_parse_required_ppe(data.get("required_ppe")))
        updates.append((ctx["org_id"], "required_ppe", req_str))

    connection = get_connection()
    try:
        connection.executemany(
            """
            INSERT INTO facility_settings (organization_id, key, value, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(organization_id, key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
            """,
            updates,
        )
        _log_audit(connection, ctx, "FACILITY_SETTINGS_UPDATED", f"Updated total_workers={total_workers} for {ctx['org_name']}.")
        connection.commit()
        facility, workers, summary = _load_facility_and_workers(connection, ctx["org_id"])
        return jsonify({"success": True, "facility": facility, "workers": workers, "summary": summary})
    finally:
        connection.close()


@app.route("/api/workers", methods=["POST"])
@require_auth(ADMIN_ROLES)
def create_worker(ctx):
    data = request.get_json(silent=True) or {}
    fields, err = _validate_worker_payload(data)
    if err:
        return jsonify({"error": err}), 400

    connection = get_connection()
    try:
        site_row = connection.execute("SELECT id FROM sites WHERE organization_id = ? ORDER BY id ASC LIMIT 1", (ctx["org_id"],)).fetchone()
        site_id = ctx["site_id"] or (site_row["id"] if site_row else 1)
        try:
            connection.execute(
                """
                INSERT INTO workers (
                    organization_id, site_id, employee_code, full_name, department,
                    assigned_zone, illness, medical_notes, fitness_status, checked_in
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ctx["org_id"], site_id, *fields),
            )
            if fields[7]:
                sync_checked_in_workers(connection, ctx["org_id"])
            _log_audit(connection, ctx, "WORKER_ADDED", f"Added worker {fields[0]} ({fields[1]}), illness='{fields[4]}', checked_in={fields[7]}.")
            connection.commit()
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                return jsonify({"error": "Employee code already exists"}), 409
            raise

        facility, workers, summary = _load_facility_and_workers(connection, ctx["org_id"])
        return jsonify({"success": True, "facility": facility, "workers": workers, "summary": summary}), 201
    finally:
        connection.close()


@app.route("/api/workers/<int:worker_id>", methods=["PUT"])
@require_auth(ADMIN_ROLES)
def update_worker(ctx, worker_id):
    data = request.get_json(silent=True) or {}
    fields, err = _validate_worker_payload(data)
    if err:
        return jsonify({"error": err}), 400

    connection = get_connection()
    try:
        try:
            cursor = connection.execute(
                """
                UPDATE workers
                SET employee_code = ?, full_name = ?, department = ?, assigned_zone = ?,
                    illness = ?, medical_notes = ?, fitness_status = ?, checked_in = ?
                WHERE id = ? AND organization_id = ?
                """,
                (*fields, worker_id, ctx["org_id"]),
            )
            if cursor.rowcount == 0:
                return jsonify({"error": "Worker not found"}), 404
            if fields[7]:
                sync_checked_in_workers(connection, ctx["org_id"])
            else:
                attendance_check_out(connection, ctx["org_id"], worker_id)
            _log_audit(connection, ctx, "WORKER_UPDATED", f"Updated worker {fields[0]} ({fields[1]}), status='{fields[6]}', checked_in={fields[7]}.")
            connection.commit()
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                return jsonify({"error": "Employee code already exists"}), 409
            raise

        facility, workers, summary = _load_facility_and_workers(connection, ctx["org_id"])
        return jsonify({"success": True, "facility": facility, "workers": workers, "summary": summary})
    finally:
        connection.close()


@app.route("/api/workers/<int:worker_id>/check_in_toggle", methods=["POST"])
@require_auth(OFFICER_ROLES)
def toggle_worker_checkin(ctx, worker_id):
    data = request.get_json(silent=True) or {}
    connection = get_connection()
    try:
        w = connection.execute(
            "SELECT id, site_id, employee_code, full_name, checked_in FROM workers WHERE id = ? AND organization_id = ?",
            (worker_id, ctx["org_id"]),
        ).fetchone()
        if not w:
            return jsonify({"error": "Worker not found"}), 404
        new_state = 1 if ("checked_in" in data and data["checked_in"]) or ("checked_in" not in data and not w["checked_in"]) else 0
        connection.execute("UPDATE workers SET checked_in = ? WHERE id = ?", (new_state, worker_id))
        if new_state:
            sync_checked_in_workers(connection, ctx["org_id"])
            _log_audit(connection, ctx, "WORKER_CHECKED_IN", f"Marked {w['employee_code']} ({w['full_name']}) as Checked In (Always On).")
        else:
            attendance_check_out(connection, ctx["org_id"], worker_id)
            _log_audit(connection, ctx, "WORKER_CHECKED_OUT", f"Marked {w['employee_code']} ({w['full_name']}) as Checked Out.")
        connection.commit()
        facility, workers, summary = _load_facility_and_workers(connection, ctx["org_id"])
        return jsonify({"success": True, "checked_in": bool(new_state), "facility": facility, "workers": workers, "summary": summary})
    finally:
        connection.close()


@app.route("/api/workers/<int:worker_id>", methods=["DELETE"])
@require_auth(ADMIN_ROLES)
def delete_worker(ctx, worker_id):
    connection = get_connection()
    try:
        cursor = connection.execute(
            "DELETE FROM workers WHERE id = ? AND organization_id = ?",
            (worker_id, ctx["org_id"]),
        )
        if cursor.rowcount == 0:
            return jsonify({"error": "Worker not found"}), 404
        _log_audit(connection, ctx, "WORKER_DELETED", f"Deleted worker record #{worker_id}.")
        connection.commit()
        facility, workers, summary = _load_facility_and_workers(connection, ctx["org_id"])
        return jsonify({"success": True, "facility": facility, "workers": workers, "summary": summary})
    finally:
        connection.close()


# ---------------- Worker Register ---------------- #

register_attendance_routes(app, require_auth, OFFICER_ROLES, ADMIN_ROLES, _log_audit)
register_guardian_routes(app, require_auth, OFFICER_ROLES, ADMIN_ROLES, get_connection)
register_user_admin_routes(app, require_auth, get_connection)
register_plant_operations_routes(app, require_auth, OFFICER_ROLES, ADMIN_ROLES, get_connection, _log_audit)
register_modular_backend(app, require_auth, OFFICER_ROLES, ADMIN_ROLES, get_connection, _log_audit, _scope_clause)


@app.route("/attendance")
def attendance_page():
    return render_template("attendance.html")


@app.route("/camera-wall")
def camera_wall_page():
    return render_template("camera_wall.html")


# ---------------- Reports Export & Audit Logs ---------------- #

@app.route("/api/reports/export", methods=["GET"])
@require_auth()
def export_report_csv(ctx):
    period = request.args.get("period", "all").lower()
    if period not in ("all", "daily", "monthly", "yearly"):
        period = "all"

    connection = get_connection()
    try:
        where, params = _scope_clause(ctx, "i")
        p_clause = _period_clause(period, "i.created_at")
        rows = connection.execute(
            f"""
            SELECT COALESCE(NULLIF(i.incident_code, ''), printf('INC-%04d', i.id)) AS incident_code,
                   o.name AS company,
                   COALESCE(s.name, '') AS site,
                   COALESCE(c.camera_code, '') AS camera,
                   i.area, i.violation_type, i.title, i.description,
                   i.severity, i.status, i.confidence, i.created_at,
                   (SELECT COUNT(*) FROM corrective_actions ca WHERE ca.incident_id = i.id) AS actions_count
            FROM incidents i
            LEFT JOIN organizations o ON o.id = i.organization_id
            LEFT JOIN sites s ON s.id = i.site_id
            LEFT JOIN cameras c ON c.id = i.camera_id
            WHERE {where} AND {p_clause}
            ORDER BY i.id DESC
            """,
            params,
        ).fetchall()

        _log_audit(connection, ctx, "REPORT_EXPORTED", f"Exported CSV incident report (period={period}, rows={len(rows)}).")
        connection.commit()

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "Incident ID", "Company", "Site", "Camera", "Area",
            "Violation Type", "Title", "Description", "Severity",
            "Status", "Confidence (%)", "Corrective Actions", "Created At",
        ])
        for r in rows:
            writer.writerow([
                r["incident_code"], r["company"], r["site"], r["camera"], r["area"],
                r["violation_type"], r["title"], r["description"], r["severity"],
                r["status"], r["confidence"], r["actions_count"], r["created_at"],
            ])

        filename = f"safety_guardian_{period}_report.csv"
        return Response(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )
    finally:
        connection.close()


@app.route("/api/users/me", methods=["GET"])
@require_auth()
def get_user_profile(ctx):
    connection = get_connection()
    try:
        u = connection.execute(
            """
            SELECT u.id, u.username, u.full_name, u.role, u.active, u.created_at,
                   COALESCE(o.name, 'Platform-Wide') AS organization_name,
                   COALESCE(s.name, 'All Sites') AS site_name
            FROM users u
            LEFT JOIN organizations o ON o.id = u.organization_id
            LEFT JOIN sites s ON s.id = u.site_id
            WHERE u.id = ?
            """,
            (ctx["user_id"],),
        ).fetchone()
        logins = connection.execute(
            """
            SELECT created_at, username, action, details
            FROM audit_logs
            WHERE (user_id = ? OR LOWER(username) = LOWER(?))
              AND action IN ('USER_LOGIN', 'LOGIN_FAILED', 'USER_LOGOUT', 'PASSWORD_CHANGED', 'USER_PASSWORD_RESET', 'USER_CREATED', 'USER_UPDATED')
            ORDER BY id DESC LIMIT 500
            """,
            (ctx["user_id"], ctx["username"]),
        ).fetchall()
        role_perms = {
            "super_admin": "Full platform access across all companies, sites, cameras, workers, incidents, zones, and audit logs",
            "company_admin": "Full control of one company, including its user accounts (only 1 per company)",
            "manager": "Full control of cameras, zones, workers, settings, and company user accounts",
            "safety_officer": "Monitor live feeds, investigate incidents, acknowledge alerts, and manage worker attendance",
            "operator": "Run live monitoring and handle incidents and alerts",
            "worker": "Read-only access to dashboards, monitoring status, and safety analytics",
        }
        profile = dict(u) if u else {
            "username": ctx["username"],
            "full_name": ctx["username"],
            "role": ctx["role"],
            "organization_name": "Active Organization",
            "site_name": "All Sites",
            "active": 1,
        }
        profile["permissions"] = role_perms.get(profile.get("role", ""), "Standard access")
        return jsonify({"success": True, "profile": profile, "login_history": [dict(r) for r in logins]})
    finally:
        connection.close()


def _query_audit_logs(connection, ctx, action_filter="", date_from=None, date_to=None, tz_minutes=0, search_q=""):
    tz = f"{max(-840, min(840, int(tz_minutes or 0))):+d} minutes"
    if ctx["role"] == "super_admin":
        where = "(organization_id = ? OR organization_id IS NULL OR action IN ('USER_LOGIN', 'LOGIN_FAILED', 'USER_LOGOUT', 'USER_CREATED', 'USER_UPDATED', 'USER_DISABLED', 'USER_ENABLED', 'USER_PASSWORD_RESET', 'PASSWORD_CHANGED'))"
        params = [ctx["org_id"]]
    else:
        where = "(organization_id = ? OR (user_id = ? AND action IN ('USER_LOGIN', 'USER_LOGOUT', 'PASSWORD_CHANGED')))"
        params = [ctx["org_id"], ctx["user_id"]]

    if action_filter == "logins":
        where += " AND action IN ('USER_LOGIN', 'LOGIN_FAILED', 'USER_LOGOUT', 'USER_CREATED', 'USER_UPDATED', 'USER_DISABLED', 'USER_ENABLED', 'USER_PASSWORD_RESET', 'PASSWORD_CHANGED')"
    elif action_filter in ("alarms", "updates"):
        where += " AND action NOT IN ('USER_LOGIN', 'LOGIN_FAILED', 'USER_LOGOUT', 'MEDICAL_DATA_VIEWED')"

    if date_from:
        where += " AND date(created_at, ?) >= date(?)"
        params += [tz, date_from]
    if date_to:
        where += " AND date(created_at, ?) <= date(?)"
        params += [tz, date_to]
    if search_q:
        like = f"%{search_q}%"
        where += " AND (LOWER(username) LIKE LOWER(?) OR LOWER(action) LIKE LOWER(?) OR LOWER(details) LIKE LOWER(?))"
        params += [like, like, like]

    rows = connection.execute(
        f"SELECT * FROM audit_logs WHERE {where} ORDER BY id DESC LIMIT 1000",
        params,
    ).fetchall()
    bounds = connection.execute(
        f"SELECT MIN(date(created_at, ?)) AS first_date, MAX(date(created_at, ?)) AS last_date, COUNT(*) AS total FROM audit_logs WHERE {where}",
        [tz, tz] + params,
    ).fetchone()
    return [dict(r) for r in rows], dict(bounds) if bounds else {}


@app.route("/api/audit_logs", methods=["GET"])
@require_auth()
def get_audit_logs(ctx):
    action_filter = (request.args.get("filter") or "").strip().lower()
    date_from = (request.args.get("from") or "").strip() or None
    date_to = (request.args.get("to") or "").strip() or None
    tz_min = request.args.get("tz", 0, type=int)
    search_q = (request.args.get("q") or "").strip()
    connection = get_connection()
    try:
        logs, bounds = _query_audit_logs(connection, ctx, action_filter, date_from, date_to, tz_min, search_q)
        return jsonify({
            "success": True,
            "logs": logs,
            "total": bounds.get("total", len(logs)),
            "first_date": bounds.get("first_date"),
            "last_date": bounds.get("last_date"),
        })
    finally:
        connection.close()


@app.route("/api/audit_logs/export", methods=["GET"])
@require_auth()
def export_audit_logs(ctx):
    action_filter = (request.args.get("filter") or "").strip().lower()
    date_from = (request.args.get("from") or "").strip() or None
    date_to = (request.args.get("to") or "").strip() or None
    tz_min = request.args.get("tz", 0, type=int)
    search_q = (request.args.get("q") or "").strip()
    connection = get_connection()
    try:
        logs, _ = _query_audit_logs(connection, ctx, action_filter, date_from, date_to, tz_min, search_q)
    finally:
        connection.close()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Timestamp (UTC)", "Username", "Action", "Details"])
    for l in logs:
        w.writerow([l.get("created_at") or "", l.get("username") or "", l.get("action") or "", l.get("details") or ""])
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit_and_login_history.csv"},
    )


# ---------------- Recording ---------------- #

@app.route("/api/record/start", methods=["POST"])
@require_auth(OFFICER_ROLES)
def start_recording(ctx):
    global recording, video_writer, recording_filename

    with recording_lock:
        if recording:
            return jsonify({"status": "already_recording", "filename": recording_filename})

        filename = time.strftime("safety_monitoring_%Y%m%d_%H%M%S.avi")
        output_path = RECORDINGS_DIR / filename

        writer = cv2.VideoWriter(
            str(output_path),
            cv2.VideoWriter_fourcc(*"MJPG"),
            5.0,
            (FRAME_WIDTH, FRAME_HEIGHT),
        )
        if not writer.isOpened():
            writer.release()
            return jsonify({"error": "Could not create recording"}), 500

        video_writer = writer
        recording_filename = filename
        recording = True

    return jsonify({"status": "recording", "filename": filename})


@app.route("/api/record/stop", methods=["POST"])
@require_auth(OFFICER_ROLES)
def stop_recording(ctx):
    global recording, video_writer, recording_filename

    with recording_lock:
        if video_writer is not None:
            video_writer.release()
            video_writer = None
        recording = False
        filename = recording_filename
        recording_filename = None

    return jsonify({"status": "stopped", "filename": filename, "download_url": f"/api/record/download/{filename}" if filename else None})


@app.route("/api/record/download/<path:filename>", methods=["GET"])
@require_auth(OFFICER_ROLES | {"viewer"})
def download_recording(ctx, filename):
    from flask import send_from_directory
    from werkzeug.utils import secure_filename
    safe = secure_filename(filename)
    path = RECORDINGS_DIR / safe
    if not safe or not path.exists():
        return jsonify({"error": "Recording not found"}), 404
    return send_from_directory(str(RECORDINGS_DIR), safe, as_attachment=True)


def _retention_loop():
    """Keep a 24/7 install from filling the disk: trim telemetry and old evidence photos."""
    telemetry_days = _env_int("RETENTION_DAYS", 30)
    evidence_days = _env_int("EVIDENCE_RETENTION_DAYS", 90)
    while True:
        try:
            if telemetry_days > 0:
                conn = get_connection()
                try:
                    cutoff = f"-{telemetry_days} days"
                    conn.execute("DELETE FROM detections WHERE detected_at < datetime('now', ?)", (cutoff,))
                    conn.execute("DELETE FROM ppe_logs WHERE checked_at < datetime('now', ?)", (cutoff,))
                    conn.commit()
                finally:
                    conn.close()
            if evidence_days > 0:
                limit = time.time() - evidence_days * 86400
                for f in EVIDENCE_DIR.glob("*.jpg"):
                    if f.stat().st_mtime < limit:
                        f.unlink(missing_ok=True)
        except Exception as exc:
            print("Retention cleanup failed:", exc)
        time.sleep(6 * 3600)


def _start_https_bridge(cert_file, key_file, target_port=5000, https_port=5443):
    """Serve HTTPS on https_port -> local Waitress HTTP on target_port, doing TLS handshake in worker threads."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))

    def _pipe(src, dst):
        try:
            while True:
                data = src.recv(16384)
                if not data:
                    break
                dst.sendall(data)
        except Exception:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.close()
                except Exception:
                    pass

    def _handle(raw_sock):
        tls_sock = None
        up_sock = None
        try:
            raw_sock.settimeout(5.0)
            tls_sock = ctx.wrap_socket(raw_sock, server_side=True)
            tls_sock.settimeout(30.0)
            up_sock = socket.create_connection(("127.0.0.1", target_port), timeout=5.0)
            up_sock.settimeout(30.0)
            threading.Thread(target=_pipe, args=(tls_sock, up_sock), daemon=True).start()
            _pipe(up_sock, tls_sock)
        except Exception:
            for s in (tls_sock, raw_sock, up_sock):
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass

    def _accept_loop():
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", https_port))
        srv.listen(64)
        print(f"HTTPS bridge listening on 0.0.0.0:{https_port} -> 127.0.0.1:{target_port}")
        while True:
            try:
                client_sock, _ = srv.accept()
                threading.Thread(target=_handle, args=(client_sock,), daemon=True).start()
            except Exception:
                time.sleep(0.1)

    threading.Thread(target=_accept_loop, daemon=True).start()


if __name__ == "__main__":
    _register_env_mobile_camera()
    threading.Thread(target=_retention_loop, daemon=True).start()
    bg_monitors.sync()
    print(f"24/7 background monitors running: {bg_monitors.active_count()}")
    print("Push alerts:", "ON" if ((TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID) or NOTIFY_WEBHOOK_URL) else "off (set TELEGRAM_* or NOTIFY_WEBHOOK_URL)")
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", 5000))
    cert_file, key_file = BASE_DIR / "cert.pem", BASE_DIR / "key.pem"
    https_port = int(os.environ.get("HTTPS_PORT", 5443))
    if cert_file.exists() and key_file.exists():
        try:
            _start_https_bridge(cert_file, key_file, target_port=port, https_port=https_port)
        except Exception as exc:
            print("WARNING: Could not start HTTPS bridge:", exc)
    if os.environ.get("USE_DEV_SERVER", "0") == "1":
        print("WARNING: using the Flask development server. Do not do this in a plant.")
        app.run(host=host, port=port, debug=False, threaded=True)
    else:
        try:
            from waitress import serve
        except ImportError:
            print("WARNING: waitress is not installed (run: pip install waitress). Starting the Flask development server instead.")
            app.run(host=host, port=port, debug=False, threaded=True)
            raise SystemExit
        if os.environ.get("COOKIE_SECURE", "0") != "1":
            print("WARNING: COOKIE_SECURE=0. Put Caddy/nginx with HTTPS in front and set TRUST_PROXY=1 and COOKIE_SECURE=1.")
        print(f"Serving with Waitress on {host}:{port}")
        serve(app, host=host, port=port, threads=int(os.environ.get("WAITRESS_THREADS", "16")))