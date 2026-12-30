import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
import ppe_detect


class T:
    def __init__(self, v): self.v = v
    def item(self): return self.v
    def tolist(self): return self.v
    def __getitem__(self, i): return self


class Box:
    def __init__(self, cls, xyxy, conf=0.9):
        self.cls, self.xyxy, self.conf = [cls], [xyxy], [conf]


class Res:
    def __init__(self, names, boxes): self.names, self.boxes = names, boxes


def mk(cls, xyxy, conf=0.9):
    b = Box.__new__(Box)
    b.cls = type("L", (), {"__getitem__": lambda s, i: T(cls)})()
    b.xyxy = type("L", (), {"__getitem__": lambda s, i: T(xyxy)})()
    b.conf = type("L", (), {"__getitem__": lambda s, i: T(conf)})()
    return b


class FakeModel:
    names = {0: "helmet", 1: "vest"}
    def __init__(self): self.calls = []
    def predict(self, source, conf, imgsz, verbose):
        self.calls.append((type(source).__name__, imgsz))
        if isinstance(source, list):  # each crop: a helmet at its top-left
            return [Res(self.names, [mk(0, [5, 5, 25, 25])]) for _ in source]
        return Res(self.names, [mk(1, [100, 100, 160, 200])]) and [Res(self.names, [mk(1, [100, 100, 160, 200])])]


def person_res(boxes):
    return [Res({0: "person"}, [mk(0, b) for b in boxes])]


def test_full_pass_plus_crops_mapped_back():
    m = FakeModel(); frame = np.zeros((480, 640, 3), np.uint8)
    out = ppe_detect.detect_ppe(m, frame, person_res([[200, 100, 300, 300], [10, 10, 60, 120]]))
    names = sorted(n for n, _ in out)
    assert names == ["helmet", "helmet", "vest"]
    helmets = [b for n, b in out if n == "helmet"]
    assert any(abs(b[0] - (200 - 15 + 5)) < 1 for b in helmets)   # crop offset applied (margin 15 % of 100 = 15)
    assert [c[0] for c in m.calls] == ["ndarray", "list"]


def test_duplicates_collapse():
    items = [("helmet", [0, 0, 10, 10], 0.5), ("helmet", [1, 1, 10, 10], 0.9), ("vest", [0, 0, 10, 10], 0.4)]
    out = ppe_detect.merge_boxes(items)
    assert len(out) == 2 and out[0][2] == 0.9


def test_crops_off_and_limit():
    m = FakeModel(); frame = np.zeros((480, 640, 3), np.uint8)
    ppe_detect.detect_ppe(m, frame, person_res([[200, 100, 300, 300]]), use_crops=False)
    assert len(m.calls) == 1
    m2 = FakeModel()
    people = [[i * 50, 10, i * 50 + 40, 110] for i in range(10)]
    ppe_detect.detect_ppe(m2, frame, person_res(people), max_crops=3)
    assert m2.calls[1][0] == "list"