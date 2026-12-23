import os
import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

DEMO_USERS = (("demo", "DEMO_PASSWORD"), ("other", "OTHER_PASSWORD"))
LEGACY_DEFAULTS = {"demo": "demo12345", "other": "other12345"}  # published in early versions; never accepted unless opted in


class Command(BaseCommand):
    help = ("Create synthetic demo users 'demo' and 'other' (the second exists to test cross-user isolation). "
            "Opt-in: does nothing unless SEED_DEMO=1, and then passwords come from DEMO_PASSWORD / OTHER_PASSWORD "
            "(applied to existing demo users too) or are generated and printed once. Without SEED_DEMO=1, demo users "
            "that still have an old published default password are disabled.")

    def handle(self, *a, **k):
        U = get_user_model()
        if os.environ.get("SEED_DEMO") != "1":
            for name, legacy in LEGACY_DEFAULTS.items():
                u = U.objects.filter(username=name).first()
                if u and u.has_usable_password() and u.check_password(legacy):
                    u.set_unusable_password(); u.save()
                    self.stdout.write(f"disabled {name}: it still had a published default password")
            self.stdout.write("SEED_DEMO is not 1: no demo users created")
            return
        for name, var in DEMO_USERS:
            u, created = U.objects.get_or_create(username=name)
            pw = os.environ.get(var)
            if pw:
                if created or not u.check_password(pw):
                    u.set_password(pw); u.save()
                    self.stdout.write(f"{'created' if created else 'updated password for'} {name}")
            elif created or not u.has_usable_password() or u.check_password(LEGACY_DEFAULTS[name]):
                pw = secrets.token_urlsafe(12)
                u.set_password(pw); u.save()
                self.stdout.write(f"{name} password generated: {pw}")
        self.stdout.write("demo users ready")
