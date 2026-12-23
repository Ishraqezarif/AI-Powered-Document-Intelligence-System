import os
from celery import Celery
from celery.signals import worker_ready
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
app = Celery("docintel")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@worker_ready.connect
def recover_interrupted(sender=None, **kwargs):
    """After a hard worker kill the broker keeps the message 'unacked' until its visibility
    timeout. On start, re-enqueue documents stuck in `processing` with no recent progress.
    Processing is idempotent (checkpointed units, atomic record replace), so a duplicate is harmless."""
    import django
    from datetime import timedelta
    from django.conf import settings
    from django.utils import timezone
    django.setup()
    from core.models import Document
    from core.tasks import process_document
    # With no other live worker nothing can still be running these documents, so recover immediately;
    # otherwise only recover documents that made no progress for WORKER_RECOVERY_STALE_S seconds.
    try:
        peers = sender.app.control.inspect(timeout=1.5).ping() or {}
    except Exception:
        peers = {"unknown": {}}
    me = getattr(sender, "hostname", None)
    others = [h for h in peers if h != me]
    stale = settings.WORKER_RECOVERY_STALE_S if others else 0
    cutoff = timezone.now() - timedelta(seconds=stale)
    ids = list(Document.objects.filter(status=Document.Status.PROCESSING, updated_at__lt=cutoff).values_list("id", flat=True))
    for i in ids:
        process_document.delay(str(i))
    if ids:
        import logging
        logging.getLogger(__name__).warning("re-enqueued %d interrupted document(s)", len(ids))
