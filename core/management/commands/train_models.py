"""Retrain the stage & risk Random Forests.

    python manage.py train_models             # synthetic bootstrap
    python manage.py train_models --from-db   # + officer-confirmed real photos & review decisions
"""
import cv2
import numpy as np
from django.core.management.base import BaseCommand

from core.models import OfficerAction, Verification
from verification import ml


class Command(BaseCommand):
    help = "Train stage and risk Random Forest models"

    def add_arguments(self, parser):
        parser.add_argument("--from-db", action="store_true", help="add officer-approved photos as labelled data")

    def handle(self, *a, **o):
        extra, risk_rows = [], []
        if o["from_db"]:
            # Approved works: the AI stage the officer accepted becomes a label; flagged+approved = officer said not misleading
            for act in OfficerAction.objects.filter(action__in=["approve", "recapture", "site_visit"]).select_related("photo__verification"):
                p = act.photo
                v = getattr(p, "verification", None) if p else None
                if not v:
                    continue
                if act.action == "approve" and not p.note.startswith("planted"):
                    data = p.image.open("rb").read(); p.image.close()
                    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                    extra.append((img, p.reported_stage))
                feat = [ (v.distance_m or 0) / max(p.work.geofence_m, 1), 0, 64 if v.reuse_ok else 2, v.blur or 0, v.brightness or 0,
                         v.screen_score or 0, 0 if v.stage_ok else 1, v.stage_confidence, p.gps_accuracy_m or 10,
                         0 if v.cluster_ok else 1, 0 if p.captured_in_app else 1]
                risk_rows.append((feat, 0 if act.action == "approve" else 1))
            self.stdout.write(f"Real samples: {len(extra)} stage, {len(risk_rows)} risk")
        s_acc, _ = ml.train_stage_model(extra=extra)
        r_acc, _ = ml.train_risk_model(extra_rows=risk_rows)
        ml.METRICS.write_text(__import__("json").dumps({"stage_accuracy_holdout": round(s_acc, 3), "risk_accuracy_holdout": round(r_acc, 3),
                                                        "real_stage_samples": len(extra), "real_risk_samples": len(risk_rows)}, indent=2))
        self.stdout.write(self.style.SUCCESS(f"stage RF {s_acc:.3f} · risk RF {r_acc:.3f}"))
