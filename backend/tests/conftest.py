import json
import os
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model

FX = Path(os.environ.get("FIXTURES_DIR", "/fixtures"))
needs_fx = pytest.mark.skipif(not (FX / "files").exists(), reason="fixtures not mounted (set FIXTURES_DIR)")


@pytest.fixture(autouse=True)
def _settings(settings, tmp_path):
    settings.STORAGE_ROOT = tmp_path / "storage"
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_TASK_EAGER_PROPAGATES = False
    settings.EMBEDDINGS_ENABLED = False  # embeddings have their own live test; keep unit tests fast
    settings.LLM_MAX_RPM = 0
    settings.SIGNUP_ENABLED = True  # production default is closed; tests that need it closed set False
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 0}  # tests that need a trusted proxy set it
    from django.core.cache import cache
    cache.clear()  # throttle counters must not leak between tests
    settings.LLM_API_KEY = settings.LLM_BASE_URL = settings.LLM_MODEL = ""  # tests must never reach a live provider
    return settings


@pytest.fixture
def fx():
    return FX / "files"


@pytest.fixture
def labels():
    return json.loads((FX / "labels" / "labels.json").read_text())


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("u1", password="pw12345678")


@pytest.fixture
def other(db):
    return get_user_model().objects.create_user("u2", password="pw12345678")


@pytest.fixture
def client(user):
    from rest_framework.test import APIClient
    c = APIClient(); c.force_authenticate(user); return c


@pytest.fixture
def mock_llm(monkeypatch, settings, labels):
    """FIXTURE MODE: returns the expected labels instead of calling a model. Records are stored with mode='fixture'."""
    settings.EXTRACTION_MODE = "fixture"
    from core.pipeline import llm

    def fake(text, hint=""):
        for fn, recs in labels.items():
            hit = [r for r in recs if r["invoice_number"] in text and (r["supplier_name"] or "") in text]
            if hit and len(hit) == len([r for r in recs if r["invoice_number"] in text]):
                out = []
                for r in hit:
                    r = {**r, "evidence": {}, "uncertain_fields": []}
                    out.append(r)
                return out, {"model": "fixture", "prompt_version": "fixture"}
        return [], {"model": "fixture", "prompt_version": "fixture"}
    monkeypatch.setattr(llm, "extract_records", fake)
    return fake
