"""NirmaanNetra AI data model.

One record per work: every photo, its verification result, every officer
decision and every review hang off the Work, so audit & vigilance get
a single evidence trail.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone


class Taluka(models.Model):
    name = models.CharField(max_length=60, unique=True)
    name_gu = models.CharField(max_length=60, blank=True)

    def __str__(self):
        return self.name


class Profile(models.Model):
    """Who a user is in the district hierarchy. DDO → TDOs (one taluka each) → Talatis (one taluka, works assigned by the TDO)."""

    class Role(models.TextChoices):
        DDO = "DDO", "District Development Officer"
        TDO = "TDO", "Taluka Development Officer"
        TALATI = "TALATI", "Talati-cum-Mantri / field staff"
        AUDIT = "AUDIT", "Audit & vigilance (read-only)"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.TALATI)
    taluka = models.ForeignKey("Taluka", null=True, blank=True, on_delete=models.PROTECT, related_name="staff")
    phone = models.CharField(max_length=15, blank=True)
    designation = models.CharField(max_length=80, blank=True)  # e.g. "Talati-cum-Mantri, Ugamedi"
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} ({self.role}{', ' + self.taluka.name if self.taluka else ''})"


class Village(models.Model):
    taluka = models.ForeignKey(Taluka, on_delete=models.CASCADE, related_name="villages")
    name = models.CharField(max_length=80)
    name_gu = models.CharField(max_length=80, blank=True)

    class Meta:
        unique_together = ("taluka", "name")

    def __str__(self):
        return f"{self.name}, {self.taluka}"


class Scheme(models.Model):
    code = models.CharField(max_length=20, unique=True)  # MGNREGA, 15FC, PMAY-G ...
    name = models.CharField(max_length=120)

    def __str__(self):
        return self.code


class Stage(models.TextChoices):
    EXCAVATION = "excavation", "Excavation"
    FOUNDATION = "foundation", "Foundation"
    CONCRETE = "concrete", "Concrete"
    COMPLETED = "completed", "Completed"


STAGE_ORDER = [Stage.EXCAVATION, Stage.FOUNDATION, Stage.CONCRETE, Stage.COMPLETED]


def stage_index(stage):
    try:
        return [s.value for s in STAGE_ORDER].index(stage)
    except ValueError:
        return -1


class Work(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        FLAGGED = "flagged", "Flagged"
        RECAPTURE = "recapture", "Re-capture requested"
        VERIFIED = "verified", "Verified"
        CLOSED = "closed", "Closed"

    work_id = models.CharField(max_length=20, unique=True)  # e.g. BT-0412
    title = models.CharField(max_length=160)
    scheme = models.ForeignKey(Scheme, on_delete=models.PROTECT)
    village = models.ForeignKey(Village, on_delete=models.PROTECT, related_name="works")
    work_type = models.CharField(max_length=60)  # Road, Farm pond, Check dam, Housing ...
    sanctioned_lat = models.FloatField()
    sanctioned_lng = models.FloatField()
    # Linear works (roads, canals): optional end point -> geofence is a corridor, not a circle
    end_lat = models.FloatField(null=True, blank=True)
    end_lng = models.FloatField(null=True, blank=True)
    geofence_m = models.PositiveIntegerField(default=100)
    sanctioned_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    reported_stage = models.CharField(max_length=20, choices=Stage.choices, default=Stage.EXCAVATION)
    ai_stage = models.CharField(max_length=20, choices=Stage.choices, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    risk_score = models.FloatField(default=0.0)  # 0 safe .. 1 high risk (1 - latest confidence)
    current_seq = models.PositiveSmallIntegerField(default=0)  # index into core.sequence.STEPS of the next set to capture
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["work_id"]

    def __str__(self):
        return f"{self.work_id} · {self.title}"

    @property
    def taluka(self):
        return self.village.taluka

    @property
    def is_linear(self):
        return self.end_lat is not None and self.end_lng is not None

    def step_label(self, lang="en"):
        from .sequence import label
        return label(self.current_seq, lang)

    def progress(self):
        from .sequence import STEPS
        return self.current_seq, len(STEPS)

    def open_submission(self):
        """The set currently with the officer (pending) or sent back (recapture), if any."""
        return self.submissions.filter(seq=self.current_seq).exclude(status=Submission.Status.APPROVED).first()


class Submission(models.Model):
    """One step of the sequence: a set of 3 photos (three sides of the site) uploaded and reviewed together."""

    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting review"
        RECAPTURE = "recapture", "Re-capture requested"
        APPROVED = "approved", "Approved"

    work = models.ForeignKey(Work, on_delete=models.CASCADE, related_name="submissions")
    seq = models.PositiveSmallIntegerField()
    stage = models.CharField(max_length=20, choices=Stage.choices)
    position = models.CharField(max_length=10)  # start / middle / end / closeup
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    client_uuid = models.CharField(max_length=64, unique=True, null=True, blank=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    submitted_at = models.DateTimeField(default=timezone.now)
    round = models.PositiveSmallIntegerField(default=1)  # 2+ after a re-capture
    ai_flagged = models.BooleanField(default=False)
    ai_confidence = models.FloatField(default=1.0)  # lowest photo confidence in the set
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    instruction = models.TextField(blank=True)  # compulsory when re-capture is requested

    class Meta:
        ordering = ["-submitted_at"]
        unique_together = ("work", "seq")

    def __str__(self):
        return f"{self.work.work_id} step {self.seq + 1}"

    def label(self, lang="en"):
        from .sequence import label
        return label(self.seq, lang)

    def current_photos(self):
        return self.photos.filter(superseded=False).select_related("verification").order_by("side")


def photo_path(instance, filename):
    return f"photos/{instance.work.work_id}/{timezone.now():%Y%m%d%H%M%S}_{filename}"


class Photo(models.Model):
    work = models.ForeignKey(Work, on_delete=models.CASCADE, related_name="photos")
    submission = models.ForeignKey(Submission, null=True, blank=True, on_delete=models.CASCADE, related_name="photos")
    side = models.PositiveSmallIntegerField(default=1)  # 1..3 within the set
    superseded = models.BooleanField(default=False)  # replaced by a re-captured photo
    officer_flag = models.BooleanField(default=False)  # officer asked for this photo to be re-taken
    image = models.ImageField(upload_to=photo_path)
    thumb = models.CharField(max_length=255, blank=True)  # stored name of the 320 px thumbnail
    client_uuid = models.CharField(max_length=64, unique=True, null=True, blank=True)  # idempotent offline sync
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    reported_stage = models.CharField(max_length=20, choices=Stage.choices)
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    gps_accuracy_m = models.FloatField(null=True, blank=True)
    captured_at = models.DateTimeField()
    uploaded_at = models.DateTimeField(default=timezone.now)
    captured_in_app = models.BooleanField(default=True)  # live camera vs gallery
    angle = models.CharField(max_length=20, blank=True)  # position: start / middle / end / closeup
    sha256 = models.CharField(max_length=64, db_index=True, blank=True)
    phash = models.CharField(max_length=64, db_index=True, blank=True)  # 256-bit perceptual hash
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"Photo {self.pk} · {self.work.work_id}"


class Verification(models.Model):
    class Decision(models.TextChoices):
        PASS = "pass", "Pass"
        FLAGGED = "flagged", "Flagged"

    photo = models.OneToOneField(Photo, on_delete=models.CASCADE, related_name="verification")
    location_ok = models.BooleanField(default=True)
    location_detail = models.CharField(max_length=255, blank=True)
    distance_m = models.FloatField(null=True, blank=True)
    time_ok = models.BooleanField(default=True)
    time_detail = models.CharField(max_length=255, blank=True)
    reuse_ok = models.BooleanField(default=True)
    reuse_detail = models.CharField(max_length=255, blank=True)
    reuse_of = models.ForeignKey(Photo, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    quality_ok = models.BooleanField(default=True)
    quality_detail = models.CharField(max_length=255, blank=True)
    blur = models.FloatField(null=True, blank=True)
    brightness = models.FloatField(null=True, blank=True)
    screen_score = models.FloatField(null=True, blank=True)
    scene_ok = models.BooleanField(default=True)  # is the photo of a work site at all? (MobileNetV2 + LR head)
    scene_detail = models.CharField(max_length=255, blank=True)
    site_score = models.FloatField(null=True, blank=True)
    scene_labels = models.JSONField(default=list)  # what the photo looks like (ImageNet top labels)
    stage_ok = models.BooleanField(default=True)
    ai_stage = models.CharField(max_length=20, choices=Stage.choices, blank=True)
    stage_confidence = models.FloatField(default=0)
    stage_probs = models.JSONField(default=dict)
    detections = models.JSONField(default=list)  # YOLO / scene objects
    cluster_ok = models.BooleanField(default=True)
    cluster_detail = models.CharField(max_length=255, blank=True)
    risk_probability = models.FloatField(default=0)  # Random Forest risk model
    confidence = models.FloatField(default=1.0)  # combined 0..1
    decision = models.CharField(max_length=10, choices=Decision.choices, default=Decision.PASS)
    reasons = models.JSONField(default=list)  # human-readable, explainable
    reasons_gu = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    def stage_detail(self):
        if not self.scene_ok:
            return "Not judged — the photo does not show a work site"
        from_idx, to_idx = stage_index(self.photo.reported_stage), stage_index(self.ai_stage)
        txt = f"AI: {self.get_ai_stage_display()} ({self.stage_confidence:.2f}) · reported: {self.photo.get_reported_stage_display()}"
        if to_idx > from_idx:
            txt += " · photo is further along than reported (under-reporting, no payment risk)"
        elif to_idx < from_idx and self.stage_ok:
            txt += " · AI not confident enough to flag"
        return txt

    def checks(self):
        return [
            ("location", self.location_ok, self.location_detail),
            ("time", self.time_ok, self.time_detail),
            ("reuse", self.reuse_ok, self.reuse_detail),
            ("quality", self.quality_ok, self.quality_detail),
            ("scene", self.scene_ok, self.scene_detail),
            ("stage", self.stage_ok, self.stage_detail()),
            ("pattern", self.cluster_ok, self.cluster_detail),
        ]


class OfficerAction(models.Model):
    class Action(models.TextChoices):
        APPROVE = "approve", "Approved"
        RECAPTURE = "recapture", "Re-capture requested"
        SITE_VISIT = "site_visit", "Site visit planned"
        CLOSE = "close", "Closed"
        NOTE = "note", "Note"

    work = models.ForeignKey(Work, on_delete=models.CASCADE, related_name="actions")
    submission = models.ForeignKey(Submission, null=True, blank=True, on_delete=models.SET_NULL, related_name="actions")
    photo = models.ForeignKey(Photo, null=True, blank=True, on_delete=models.SET_NULL)
    officer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=20, choices=Action.choices)
    agreed_with_ai = models.BooleanField(null=True)
    reason = models.TextField(blank=True)
    reason_gu = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class AuditLog(models.Model):
    """Append-only trail of every action (upload, verify, decide, user & site changes)."""
    at = models.DateTimeField(auto_now_add=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    event = models.CharField(max_length=40)
    work = models.ForeignKey(Work, null=True, blank=True, on_delete=models.SET_NULL)
    detail = models.TextField(blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-at"]

    @classmethod
    def log(cls, event, work=None, user=None, detail="", request=None):
        ip = None
        if request is not None:
            ip = request.META.get("REMOTE_ADDR")
            if user is None and request.user.is_authenticated:
                user = request.user
        return cls.objects.create(event=event, work=work, user=user, detail=detail, ip=ip)


class Notification(models.Model):
    """In-app notification (bell icon) for DDO, TDO and Talati, in English and Gujarati."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=30)  # submitted / ai_flagged / approved / recapture / assigned / user_added / site_added / closed
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=400, blank=True)
    title_gu = models.CharField(max_length=160, blank=True)
    body_gu = models.CharField(max_length=400, blank=True)
    work = models.ForeignKey(Work, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    link = models.CharField(max_length=200, blank=True)
    level = models.CharField(max_length=10, default="info")  # info / success / warning / danger
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "read_at"])]
