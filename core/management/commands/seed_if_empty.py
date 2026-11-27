"""Used by build.sh: create the demo only when the database has no sites yet (or NN_RESEED=1).

With the built-in SQLite file this is every deploy (fresh demo each time). With a permanent database
(Supabase / DATABASE_URL) it happens once — later deploys keep all real data.
"""
import os

from django.core.management import call_command
from django.core.management.base import BaseCommand

from core.models import Work


class Command(BaseCommand):
    help = "Seed the demo only if the database is empty (or NN_RESEED=1)"

    def handle(self, *a, **o):
        if Work.objects.exists() and os.environ.get("NN_RESEED") != "1":
            self.stdout.write(self.style.SUCCESS(f"Database already has {Work.objects.count()} sites — keeping the data (set NN_RESEED=1 to rebuild the demo)."))
            from verification import ml  # make sure the AI models exist in this deploy
            ml.load_stage_model(); ml.load_risk_model()
            return
        if os.environ.get("NN_SEED", "demo") == "none":
            from verification import ml
            ml.train_all()
            call_command("create_admin_users")
            return
        call_command("seed_demo", works=int(os.environ.get("NN_DEMO_WORKS", "20")))
