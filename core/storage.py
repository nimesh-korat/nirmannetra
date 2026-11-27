"""Photo storage.

Local disk by default (development, Render demo). When NN_S3_BUCKET is set (e.g. Supabase Storage), photos are kept in
that private bucket and served back through the app at /media/... to signed-in users only — so links stay the same,
the field app can cache them for offline history, and nothing is public.
"""
from django.core.files.storage import default_storage, storages

try:
    from storages.backends.s3 import S3Storage
except ImportError:  # django-storages not installed: local disk only
    S3Storage = object


class PrivateS3Storage(S3Storage):
    def url(self, name, *args, **kwargs):
        return "/media/" + name.lstrip("/")


def using_s3():
    return S3Storage is not object and isinstance(storages["default"], PrivateS3Storage)


def delete_prefix(prefix):
    """Remove every stored file under a folder (used when the demo is re-created)."""
    if using_s3():
        storages["default"].bucket.objects.filter(Prefix=prefix.rstrip("/") + "/").delete()
        return
    import shutil
    from django.conf import settings
    shutil.rmtree(settings.MEDIA_ROOT / prefix, ignore_errors=True)
