"""Train a PPE model for this site and install it as ppe_model.pt.

1. Get a dataset in YOLO format (a folder with data.yaml). Good starting points:
   - the "Construction Site Safety" dataset (classes Hardhat, NO-Hardhat, Safety Vest, NO-Safety Vest,
     Mask, NO-Mask, Person ...) from Roboflow Universe or Kaggle (export as "YOLOv8").
   - then ADD 150-300 photos from YOUR plant (your helmets, vests, lighting and camera angles), labelled
     with the same classes (Roboflow or CVAT). This step is what makes accuracy reliable on site.
2. Train:
       python train_ppe.py --data C:\\path\\to\\dataset\\data.yaml
   (a GPU is strongly recommended; add --device 0. On CPU use --epochs 30 --model yolo11n.pt and expect hours)
3. Check, then restart the app:
       python check_ppe_model.py
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True, help="path to the dataset's data.yaml")
    ap.add_argument("--model", default="yolo11s.pt", help="starting weights (yolo11n.pt faster, yolo11m.pt more accurate)")
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=-1, help="-1 picks automatically")
    ap.add_argument("--device", default=None, help="0 for the first GPU, cpu for CPU")
    a = ap.parse_args()
    if not Path(a.data).exists():
        sys.exit(f"{a.data} not found.")

    from ultralytics import YOLO

    model = YOLO(a.model)
    model.train(data=a.data, epochs=a.epochs, imgsz=a.imgsz, batch=a.batch, patience=20,
                project="runs/ppe", name="train", exist_ok=True, device=a.device)
    best = Path(model.trainer.best)
    print("\nChecking the best model on the validation images...")
    metrics = YOLO(str(best)).val(data=a.data, imgsz=a.imgsz)
    print(f"\nOverall: precision {metrics.box.mp:.2f} | recall {metrics.box.mr:.2f} | mAP50 {metrics.box.map50:.2f}")
    names = YOLO(str(best)).names
    for idx, ap50 in zip(metrics.box.ap_class_index, metrics.box.ap50):
        flag = "" if ap50 >= 0.6 else "   <- weak: add more labelled photos of this class"
        print(f"  {names[int(idx)]:<22} AP50 {ap50:.2f}{flag}")
    shutil.copy2(best, "ppe_model.pt")
    print("\nInstalled as ppe_model.pt. Restart the app; Live Monitoring should now say 'Custom PPE Model'.")
    subprocess.run([sys.executable, str(Path(__file__).with_name("check_ppe_model.py")), "ppe_model.pt"])


if __name__ == "__main__":
    main()