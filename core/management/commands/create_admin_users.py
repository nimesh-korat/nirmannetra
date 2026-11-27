"""For a real pilot without demo data (NN_SEED=none): create only the DDO and admin accounts.

Passwords come from NN_DDO_PASSWORD / NN_ADMIN_PASSWORD (set them in Render → Environment).
"""
import os

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from core.models import Profile


class Command(BaseCommand):
    def handle(self, *a, **o):
        for uname, role, env in (("admin", None, "NN_ADMIN_PASSWORD"), ("ddo", "DDO", "NN_DDO_PASSWORD")):
            pw = os.environ.get(env)
            if not pw:
                self.stderr.write(f"{env} not set — skipping {uname}")
                continue
            u, created = User.objects.get_or_create(username=uname)
            if created:
                u.set_password(pw)
                u.is_staff = u.is_superuser = role is None
                u.save()
                if role:
                    Profile.objects.get_or_create(user=u, defaults={"role": role, "designation": "District Development Officer, Botad"})
                self.stdout.write(self.style.SUCCESS(f"created {uname}"))
