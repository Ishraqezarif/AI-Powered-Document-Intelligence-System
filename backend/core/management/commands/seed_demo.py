import os
import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = ("Create synthetic demo users 'demo' and 'other' (the second exists to test cross-user isolation). "
            "Opt-in: does nothing unless SEED_DEMO=1. Passwords come from DEMO_PASSWORD / OTHER_PASSWORD, "
            "otherwise random ones are generated and printed once.")

    def handle(self, *a, **k):
        if os.environ.get("SEED_DEMO") != "1":
            self.stdout.write("SEED_DEMO is not 1: no demo users created")
            return
        U = get_user_model()
        for name, var in (("demo", "DEMO_PASSWORD"), ("other", "OTHER_PASSWORD")):
            u, created = U.objects.get_or_create(username=name)
            if created:
                pw = os.environ.get(var) or secrets.token_urlsafe(12)
                u.set_password(pw); u.save()
                self.stdout.write(f"created {name}" + ("" if os.environ.get(var) else f" with generated password: {pw}"))
        self.stdout.write("demo users ready")
