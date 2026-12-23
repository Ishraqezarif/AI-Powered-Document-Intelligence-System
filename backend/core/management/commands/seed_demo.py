from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create synthetic demo users (demo/demo12345 and other/other12345)."

    def handle(self, *a, **k):
        U = get_user_model()
        for name, pw in (("demo", "demo12345"), ("other", "other12345")):
            u, created = U.objects.get_or_create(username=name)
            if created:
                u.set_password(pw); u.save()
        self.stdout.write("demo users ready")
