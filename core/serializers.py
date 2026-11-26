from rest_framework import serializers

from .models import Photo, Stage, Verification, Work


class WorkSerializer(serializers.ModelSerializer):
    village = serializers.CharField(source="village.name")
    village_gu = serializers.CharField(source="village.name_gu")
    taluka = serializers.CharField(source="village.taluka.name")
    scheme = serializers.CharField(source="scheme.code")
    last_reasons = serializers.SerializerMethodField()
    photo_count = serializers.IntegerField(source="photos.count", read_only=True)

    class Meta:
        model = Work
        fields = ["work_id", "title", "scheme", "village", "village_gu", "taluka", "work_type", "sanctioned_lat", "sanctioned_lng",
                  "end_lat", "end_lng", "geofence_m", "reported_stage", "ai_stage", "status", "risk_score", "last_reasons", "photo_count"]

    def get_last_reasons(self, w):
        p = w.photos.select_related("verification").first()
        v = getattr(p, "verification", None) if p else None
        if not v:
            return {"en": [], "gu": [], "confidence": None}
        return {"en": v.reasons, "gu": v.reasons_gu, "confidence": v.confidence}


class PhotoUploadSerializer(serializers.Serializer):
    work_id = serializers.CharField()
    image = serializers.ImageField()
    reported_stage = serializers.ChoiceField(choices=Stage.choices)
    lat = serializers.FloatField(required=False, allow_null=True)
    lng = serializers.FloatField(required=False, allow_null=True)
    accuracy = serializers.FloatField(required=False, allow_null=True)
    captured_at = serializers.DateTimeField()
    client_uuid = serializers.CharField(required=False, allow_blank=True)
    captured_in_app = serializers.BooleanField(default=True)
    angle = serializers.CharField(required=False, allow_blank=True)
    note = serializers.CharField(required=False, allow_blank=True)


class VerificationSerializer(serializers.ModelSerializer):
    work_id = serializers.CharField(source="photo.work.work_id")
    photo_id = serializers.IntegerField(source="photo.id")
    client_uuid = serializers.CharField(source="photo.client_uuid")

    class Meta:
        model = Verification
        fields = ["photo_id", "work_id", "client_uuid", "decision", "confidence", "risk_probability", "ai_stage", "stage_confidence",
                  "stage_probs", "location_ok", "location_detail", "time_ok", "time_detail", "reuse_ok", "reuse_detail",
                  "quality_ok", "quality_detail", "scene_ok", "scene_detail", "site_score", "scene_labels", "stage_ok", "cluster_ok", "cluster_detail",
                  "reasons", "reasons_gu", "detections", "created_at"]
