"""Check / fetch the AI model files.

    python manage.py setup_models          # verify; download the scene model if it is missing
    python manage.py setup_models --yolo   # also fetch YOLOv8n weights (needs: pip install ultralytics)

The repository already ships ml_models/mobilenetv2-feat.onnx (ONNX model-zoo MobileNetV2-12 with its pooled
features exposed as a second output), imagenet_classes.txt and the trained site_head.joblib, so this is only
needed if those files were removed.
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

ONNX_URL = "https://media.githubusercontent.com/media/onnx/models/main/validated/vision/classification/mobilenet/model/mobilenetv2-12.onnx"
LABELS_URL = "https://raw.githubusercontent.com/pytorch/hub/master/imagenet_classes.txt"
YOLO_URL = "https://github.com/ultralytics/assets/releases/download/v8.2.0/yolov8n.pt"


class Command(BaseCommand):
    help = "Verify / download model files"

    def add_arguments(self, parser):
        parser.add_argument("--yolo", action="store_true")

    def handle(self, *a, **o):
        import requests
        d = Path(settings.NN["MODEL_DIR"]); d.mkdir(exist_ok=True)
        from verification import scene
        if not scene.LABELS.exists():
            scene.LABELS.write_text(requests.get(LABELS_URL, timeout=60).text); self.stdout.write("labels ✓")
        if not scene.ONNX.exists():
            self.stdout.write("Downloading MobileNetV2 (14 MB)…")
            raw = d / "mobilenetv2-12.onnx"
            raw.write_bytes(requests.get(ONNX_URL, timeout=300).content)
            try:
                import onnx
            except ImportError:
                self.stderr.write("pip install onnx  (needed once to expose the feature layer)"); return
            m = onnx.load(str(raw))
            feat = [n for n in m.graph.node if n.op_type == "Reshape"][-1].output[0]
            m.graph.output.append(onnx.helper.make_tensor_value_info(feat, onnx.TensorProto.FLOAT, ["N", 1280]))
            onnx.save(m, str(scene.ONNX)); raw.unlink()
            scene._net.cache_clear()
        self.stdout.write(f"scene model {'✓' if scene._net() else '✗'} · site head {'✓' if scene.HEAD.exists() else '✗ (run train_site_model --download)'}")
        if o["yolo"]:
            w = Path(settings.NN["YOLO_WEIGHTS"])
            if not w.exists():
                w.write_bytes(requests.get(YOLO_URL, timeout=300).content)
            self.stdout.write("YOLO weights ✓ (also: pip install ultralytics)")
        from verification import ml
        ml.load_stage_model(); ml.load_risk_model()
        self.stdout.write(self.style.SUCCESS("Models ready."))
