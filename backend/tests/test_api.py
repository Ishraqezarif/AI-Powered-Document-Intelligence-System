"""API + pipeline integration. The LLM is mocked in FIXTURE MODE (records carry mode='fixture'); OCR/parsers are real."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from core.models import Chunk, Comparison, Document, Record
from core.pipeline import llm, readers
from .conftest import needs_fx

pytestmark = [needs_fx, pytest.mark.django_db(transaction=False)]


@pytest.fixture
def up(client, fx, django_capture_on_commit_callbacks):
    def _up(*names, c=None):
        c = c or client
        files = [SimpleUploadedFile(n, (fx / n).read_bytes()) for n in names]
        with django_capture_on_commit_callbacks(execute=True):
            r = c.post("/api/v1/documents", {"files": files}, format="multipart")
        assert r.status_code == 202, r.content
        return r.json()
    return _up


def doc_id(res, name):
    return next(f["document_id"] for f in res["files"] if f["filename"] == name)


def test_health_ready_and_openapi(client):
    c = APIClient()
    assert c.get("/api/v1/health").json() == {"status": "ok"}
    r = c.get("/api/v1/ready"); assert r.status_code == 200 and r.json()["database"] == "ok"
    assert c.get("/api/v1/schema/").status_code == 200


def test_auth_required_and_login_logout(user):
    c = APIClient()
    assert c.get("/api/v1/documents").status_code == 403
    assert c.post("/api/v1/auth/login", {"username": "u1", "password": "bad"}, format="json").status_code == 400
    assert c.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200
    assert c.get("/api/v1/documents").status_code == 200
    assert c.post("/api/v1/auth/logout").status_code == 204 and c.get("/api/v1/documents").status_code == 403


def test_mixed_batch_per_file_results_and_isolation(up, client, mock_llm):
    res = up("acme_inv0042_a.pdf", "corrupt.pdf", "fake_image.png", "wrong_ext.pdf", "invoices_semicolon.csv")
    assert (res["accepted"], res["rejected"]) == (3, 2)
    by = {f["filename"]: f for f in res["files"]}
    assert not by["fake_image.png"]["accepted"] and "Unsupported" in by["fake_image.png"]["reason"]
    assert "content is PNG" in by["wrong_ext.pdf"]["reason"]
    b = client.get(f"/api/v1/batches/{res['batch_id']}").json()
    st = {d["filename"]: d["status"] for d in b["documents"]}
    assert st["acme_inv0042_a.pdf"] == "completed" and st["invoices_semicolon.csv"] == "completed"
    assert st["corrupt.pdf"] == "failed" and st["fake_image.png"] == "rejected" and b["finished"]
    s = client.get(f"/api/v1/documents/{by['corrupt.pdf']['document_id']}/status").json()
    assert "corrupt" in s["failure_reason"] and s["attempt_history"][0]["status"] == "failed"


def test_results_have_evidence_and_fixture_label(up, client, mock_llm):
    res = up("acme_inv0042_a.pdf")
    r = client.get(f"/api/v1/documents/{doc_id(res, 'acme_inv0042_a.pdf')}/results").json()
    rec = r["records"][0]
    assert rec["invoice_number"] == "INV-0042" and rec["total"] == "110.00" and rec["mode"] == "fixture"
    assert len(rec["line_items"]) == 2 and rec["issues"] == [] and rec["review_status"] == "not_required"


def test_spreadsheet_records_use_cell_evidence_no_llm_needed(up, client, settings):
    settings.EXTRACTION_MODE = "llm"  # LLM unconfigured: spreadsheet path must still work
    res = up("sheet_multi.xlsx")
    r = client.get(f"/api/v1/documents/{doc_id(res, 'sheet_multi.xlsx')}/results").json()
    assert [x["invoice_number"] for x in r["records"]] == ["000123", "000124"]
    assert r["records"][0]["evidence"]["total"]["ref"].startswith("Invoices!K") and r["records"][0]["mode"] == "deterministic"
    assert any("Notes" in w for w in r["document"]["warnings"])


def test_llm_not_configured_is_explicit_and_text_search_still_works(up, client, settings):
    settings.EXTRACTION_MODE = "llm"; settings.LLM_API_KEY = ""
    res = up("acme_inv0042_a.pdf"); d = doc_id(res, "acme_inv0042_a.pdf")
    s = client.get(f"/api/v1/documents/{d}/status").json()
    assert s["status"] == "partial" and "LLM is not configured" in s["failure_reason"]
    assert client.get(f"/api/v1/documents/{d}/results").json()["records"] == []
    hits = client.get("/api/v1/search?q=Cable%20tie&mode=keyword").json()
    assert hits["count"] >= 1 and "<b>" in hits["results"][0]["snippet"]


def test_permanent_provider_failure_marks_failed_with_reason(up, client, monkeypatch, settings):
    settings.EXTRACTION_MODE = "fixture"
    def boom(*a, **k): raise llm.LLMError("LLM credentials rejected (check LLM_API_KEY).", transient=False)
    monkeypatch.setattr(llm, "extract_records", boom)
    res = up("acme_inv0042_a.pdf"); d = doc_id(res, "acme_inv0042_a.pdf")
    s = client.get(f"/api/v1/documents/{d}/status").json()
    assert s["status"] == "failed" and "credentials" in s["failure_reason"]


def test_retry_rules_and_idempotency(up, client, mock_llm, monkeypatch, django_capture_on_commit_callbacks):
    res = up("acme_inv0042_a.pdf", "corrupt.pdf"); good, bad = doc_id(res, "acme_inv0042_a.pdf"), doc_id(res, "corrupt.pdf")
    assert client.post(f"/api/v1/documents/{good}/retry").status_code == 409  # completed: nothing to retry
    from core.tasks import process_document
    process_document(good); process_document(good)  # reprocessing never duplicates results
    assert Record.objects.filter(document_id=good).count() == 1 and Chunk.objects.filter(document_id=good, ref="record").count() == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(f"/api/v1/documents/{bad}/retry").status_code == 202
    assert Document.objects.get(pk=bad).attempts == 2
    rej = up("fake_image.png"); assert client.post(f"/api/v1/documents/{doc_id(rej, 'fake_image.png')}/retry").status_code == 409


def test_partial_page_failure_is_surfaced_and_retry_redoes_only_failed_page(up, client, mock_llm, monkeypatch, django_capture_on_commit_callbacks):
    orig = readers.pdf_page; calls = []
    def flaky(doc, i):
        calls.append(i)
        if i == 1: raise RuntimeError("ocr engine crashed")
        return orig(doc, i)
    monkeypatch.setattr(readers, "pdf_page", flaky); monkeypatch.setattr("core.tasks.time.sleep", lambda s: None)
    res = up("multi_invoice.pdf"); d = doc_id(res, "multi_invoice.pdf")
    s = client.get(f"/api/v1/documents/{d}/status").json()
    assert s["status"] == "partial" and s["failed_units"] == 1 and s["completed_units"] == 2 and s["total_units"] == 3
    assert s["failed_unit_details"][0]["index"] == 2
    r = client.get(f"/api/v1/documents/{d}/results").json()
    assert any(i["rule_code"] == "unit_failed" for i in r["document_issues"]) and r["document"]["review_status"] == "pending"
    monkeypatch.setattr(readers, "pdf_page", orig); calls.clear()
    spy = []; monkeypatch.setattr(readers, "pdf_page", lambda doc, i: (spy.append(i), orig(doc, i))[1])
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(f"/api/v1/documents/{d}/retry").status_code == 202
    assert spy == [1]  # only the failed page was reprocessed (checkpointed pages skipped)
    assert client.get(f"/api/v1/documents/{d}/status").json()["status"] == "completed"
    assert len(client.get(f"/api/v1/documents/{d}/results").json()["records"]) == 3


def test_resume_after_worker_interruption(up, user, fx, monkeypatch, settings):
    from core import tasks
    from core.models import Batch
    from core.pipeline import files
    key, sha, size, kind = files.store_stream([(fx / "multi_invoice.pdf").read_bytes()], "multi_invoice.pdf")
    d = Document.objects.create(batch=Batch.objects.create(owner=user), owner=user, original_filename="m.pdf", storage_key=key, sha256=sha, size=size, detected_type="pdf")
    orig = readers.pdf_page
    def killed(doc, i):
        if i == 2: raise SystemExit("worker killed")  # BaseException escapes the task like a SIGKILL would
        return orig(doc, i)
    monkeypatch.setattr(readers, "pdf_page", killed)
    with pytest.raises(SystemExit):
        tasks.read_units(d)
    assert d.units.filter(ok=True).count() == 2
    seen = []; monkeypatch.setattr(readers, "pdf_page", lambda doc, i: (seen.append(i), orig(doc, i))[1])
    tasks.read_units(d)
    assert seen == [2] and d.units.filter(ok=True).count() == 3


def test_cross_user_access_is_denied_everywhere(up, client, other, mock_llm):
    res = up("acme_inv0042_a.pdf"); d = doc_id(res, "acme_inv0042_a.pdf")
    rid = Record.objects.get(document_id=d).id
    o = APIClient(); o.force_authenticate(other)
    for path in (f"/documents/{d}/results", f"/documents/{d}/status", f"/documents/{d}/source", f"/documents/{d}/source?page=1",
                 f"/records/{rid}", f"/records/{rid}/history", f"/batches/{res['batch_id']}"):
        assert o.get("/api/v1" + path).status_code == 404, path
    assert o.post(f"/api/v1/documents/{d}/retry").status_code == 404
    assert o.patch(f"/api/v1/records/{rid}", {"version": 1, "changes": {"total": "1"}}, format="json").status_code == 404
    assert o.post(f"/api/v1/records/{rid}/review", {"status": "resolved"}, format="json").status_code == 404
    assert o.get("/api/v1/search?q=INV-0042").json()["count"] == 0 and o.get("/api/v1/documents").json()["count"] == 0
    mine = up("acme_inv0042_b.pdf"); 
    r = o.post("/api/v1/comparisons", {"left_document": d, "right_document": doc_id(mine, "acme_inv0042_b.pdf")}, format="json")
    assert r.status_code == 404


def test_correction_conflict_validation_history_and_staleness(up, client, mock_llm, django_capture_on_commit_callbacks):
    a, x = up("acme_inv0042_a.pdf"), up("acme_inv0042_excel_mismatch.xlsx")
    da, dx = doc_id(a, "acme_inv0042_a.pdf"), doc_id(x, "acme_inv0042_excel_mismatch.xlsx")
    with django_capture_on_commit_callbacks(execute=True):
        c = client.post("/api/v1/comparisons", {"left_document": da, "right_document": dx}, format="json").json()
    cid = c["id"]; cr = client.get(f"/api/v1/comparisons/{cid}").json()
    assert cr["kind"] == "pdf_excel" and cr["summary"]["counts"] == {"mismatched": 1} and cr["version"] == 1
    tot = next(d for d in cr["matches"][0]["differences"] if d["field"] == "total")
    assert (tot["left"], tot["right"], tot["delta"], tot["currency"]) == ("110.00", "115.00", "5.00", "USD")
    assert tot["left_ref"] == "p1" or tot["left_ref"]; assert tot["right_ref"].startswith("Invoices!K")
    rid = Record.objects.get(document_id=dx).id
    p = lambda v, ch: client.patch(f"/api/v1/records/{rid}", {"version": v, "changes": ch}, format="json")
    assert p(None, {"total": "1"}).status_code == 400 and p(9, {"total": "110.00"}).status_code == 409
    assert p(1, {"total": "abc"}).status_code == 400 and p(1, {"bogus": "x"}).status_code == 400 and p(1, {"currency": "$"}).status_code == 400
    ok = p(1, {"total": "110.00"}); assert ok.status_code == 200 and ok.json()["version"] == 2
    assert not [i for i in ok.json()["issues"] if i["rule_code"] == "total_mismatch"]
    assert client.get(f"/api/v1/comparisons/{cid}").json()["stale"] is True
    h = client.get(f"/api/v1/records/{rid}/history").json()
    assert h["original_extraction"]["total"] == "115.00" and h["corrections"][0]["old_value"] == "115.00" and h["corrections"][0]["actor"] == "u1"
    with django_capture_on_commit_callbacks(execute=True):
        client.post(f"/api/v1/comparisons/{cid}/recompute")
    new = client.get(f"/api/v1/comparisons/{cid}").json()
    assert new["version"] == 2 and new["stale"] is False and new["summary"]["counts"] == {"matched": 1}
    old = client.get(f"/api/v1/comparisons/{cid}?version=1").json()
    assert old["matches"][0]["status"] == "mismatched"  # original discrepancy remains in history
    assert [h["version"] for h in new["summary"]["history"]] == [1, 2]


def test_pdf_pdf_identical_matches_and_other_supplier_never_matches(up, client, mock_llm, django_capture_on_commit_callbacks):
    r = up("acme_inv0042_a.pdf", "acme_inv0042_b.pdf", "unrelated_inv0042.pdf")
    a, b, u = (doc_id(r, n) for n in ("acme_inv0042_a.pdf", "acme_inv0042_b.pdf", "unrelated_inv0042.pdf"))
    def run(l, rr):
        with django_capture_on_commit_callbacks(execute=True):
            c = client.post("/api/v1/comparisons", {"left_document": l, "right_document": rr}, format="json").json()
        return client.get(f"/api/v1/comparisons/{c['id']}").json()
    same = run(a, b); assert same["kind"] == "pdf_pdf" and same["summary"]["counts"] == {"matched": 1}
    diff = run(a, u); assert diff["summary"]["counts"] == {"missing_right": 1, "missing_left": 1}
    assert "different supplier" in diff["matches"][0]["right"]["note"]
    assert client.post("/api/v1/comparisons", {"left_document": a, "right_document": a}, format="json").status_code == 400


def test_ambiguous_pairing_and_manual_resolution(user, client, django_capture_on_commit_callbacks):
    from core.models import Batch
    from core.validation import sync_record_keys
    b = Batch.objects.create(owner=user)
    mk = lambda n: Document.objects.create(batch=b, owner=user, original_filename=n, detected_type="pdf", status="completed")
    L, R = mk("l.pdf"), mk("r.pdf")
    def rec(d, o, **kw):
        r = Record(document=d, ordinal=o, invoice_number="INV-1", supplier_name="Acme", total="10.00", currency="USD", **kw); sync_record_keys(r); r.save(); return r
    l = rec(L, 0); r1 = rec(R, 0); r2 = rec(R, 1)
    with django_capture_on_commit_callbacks(execute=True):
        c = client.post("/api/v1/comparisons", {"left_document": str(L.id), "right_document": str(R.id)}, format="json").json()
    cr = client.get(f"/api/v1/comparisons/{c['id']}").json()
    assert cr["matches"][0]["status"] == "ambiguous" and set(cr["matches"][0]["candidates"]) == {r1.id, r2.id}  # never forced
    with django_capture_on_commit_callbacks(execute=True):
        assert client.patch(f"/api/v1/comparisons/{c['id']}/matches", {"pairings": [{"left_record": l.id, "right_record": r2.id}]}, format="json").status_code == 202
    cr = client.get(f"/api/v1/comparisons/{c['id']}").json()
    m = next(x for x in cr["matches"] if x["left_record_id"] == l.id)
    assert m["status"] == "matched" and m["manual"] and m["right_record_id"] == r2.id
    assert client.patch(f"/api/v1/comparisons/{c['id']}/matches", {"pairings": [{"left_record": l.id, "right_record": 999999}]}, format="json").status_code == 400


def test_duplicate_detection_and_review_queue(up, client, mock_llm):
    first = up("acme_inv0042_a.pdf"); second = up("acme_inv0042_a.pdf")
    d2 = doc_id(second, "acme_inv0042_a.pdf")
    assert second["files"][0]["duplicate_of"] == doc_id(first, "acme_inv0042_a.pdf")  # exact checksum duplicate
    r = client.get(f"/api/v1/documents/{d2}/results").json()
    codes = {i["rule_code"] for i in r["document_issues"]} | {i["rule_code"] for rec in r["records"] for i in rec["issues"]}
    assert {"duplicate_file", "duplicate_invoice"} <= codes
    assert Document.objects.filter(pk=doc_id(first, "acme_inv0042_a.pdf")).exists()  # never auto-deleted
    q = client.get("/api/v1/review-queue").json()
    assert q["count"] >= 1
    rid = q["results"][0]["record_id"]
    assert client.post(f"/api/v1/records/{rid}/review", {"status": "resolved"}, format="json").json()["review_status"] == "resolved"


def test_search_filters_modes_and_embedding_fallback(up, client, mock_llm):
    up("acme_inv0042_a.pdf", "multi_invoice.pdf")
    g = lambda q: client.get("/api/v1/search?" + q).json()
    assert g("q=INV0042&mode=keyword")["results"][0]["match"] == "exact_identifier"
    assert g("q=MI-0102")["count"] == 1
    assert g("q=Acme&currency=USD")["count"] >= 1 and g("q=Acme&currency=EUR")["count"] == 0
    assert g("q=MI-0102&date_from=2030-01-01")["count"] == 0
    assert g("q=Acme&min_amount=100&max_amount=120")["count"] == 1  # INV-0042 total 110.00
    sem = client.get("/api/v1/search?q=steel&mode=semantic"); assert sem.status_code == 503 and sem.json()["semantic_available"] is False
    hy = g("q=INV-0042&mode=hybrid"); assert hy["semantic_available"] is False and hy["count"] >= 1  # keyword still works
    assert client.get("/api/v1/search?q=x&mode=bogus").status_code == 400 and client.get("/api/v1/search").status_code == 400


def test_source_preview_and_download_headers(up, client):
    res = up("acme_inv0042_scan_clean.png", "invoices_semicolon.csv"); i, c = doc_id(res, "acme_inv0042_scan_clean.png"), doc_id(res, "invoices_semicolon.csv")
    p = client.get(f"/api/v1/documents/{i}/source?page=1"); assert p.status_code == 200 and p["Content-Type"] == "image/png" and p["X-Content-Type-Options"] == "nosniff"
    assert client.get(f"/api/v1/documents/{i}/source?page=9").status_code == 404
    assert client.get(f"/api/v1/documents/{i}/source?page=abc").status_code == 400
    s = client.get(f"/api/v1/documents/{c}/source?sheet=1").json(); assert s["rows"][1]["cells"]["A2"] == "000123"
    dl = client.get(f"/api/v1/documents/{c}/source"); assert "attachment" in dl["Content-Disposition"]


def test_login_is_rate_limited(user):
    from core.views import LoginThrottle
    old = LoginThrottle.THROTTLE_RATES
    LoginThrottle.THROTTLE_RATES = {**old, "login": "10/min"}
    try:
        c = APIClient(); codes = [c.post("/api/v1/auth/login", {"username": "u1", "password": "x"}, format="json").status_code for _ in range(12)]
    finally:
        LoginThrottle.THROTTLE_RATES = old
    assert 429 in codes


# ---- security hardening
def test_login_requires_csrf_token(user):
    from rest_framework.test import APIClient
    c = APIClient(enforce_csrf_checks=True)
    r = c.post("/api/v1/auth/login", {"username": "demo", "password": "x"}, format="json")
    assert r.status_code == 403


def test_failed_logins_limited_per_user_and_ip(user, settings):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_USER_IP = 3
    a = APIClient(REMOTE_ADDR="10.0.0.1")
    codes = [a.post("/api/v1/auth/login", {"username": "u1", "password": "bad"}, format="json").status_code for _ in range(4)]
    assert codes == [400, 400, 400, 429]
    # the correct password is refused from the blocked source too ...
    assert a.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 429
    # ... but the real user on another address is not locked out
    b = APIClient(REMOTE_ADDR="10.0.0.2")
    assert b.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200


def test_known_device_not_locked_out_by_attacker_on_same_ip(user, settings):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_USER_IP = 3
    real = APIClient(REMOTE_ADDR="10.9.0.1")
    assert real.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200
    assert "known_device" in real.cookies
    real.post("/api/v1/auth/logout")
    attacker = APIClient(REMOTE_ADDR="10.9.0.1")  # same (proxy) address, no device cookie
    codes = [attacker.post("/api/v1/auth/login", {"username": "u1", "password": "bad"}, format="json").status_code for _ in range(5)]
    assert codes[-1] == 429
    assert real.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200


def test_successful_logins_do_not_count(user, settings):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_USER_IP = 2
    for _ in range(5):
        assert APIClient().post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200


def test_failed_logins_backstop_per_username(user, settings):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_USER_IP, settings.LOGIN_FAILS_PER_USER = 100, 4
    for i in range(4):
        APIClient(REMOTE_ADDR=f"10.0.1.{i}").post("/api/v1/auth/login", {"username": "u1", "password": "bad"}, format="json")
    assert APIClient(REMOTE_ADDR="10.0.2.1").post("/api/v1/auth/login", {"username": "u1", "password": "bad"}, format="json").status_code == 429


def test_seed_demo_is_opt_in(monkeypatch, db):
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    monkeypatch.delenv("SEED_DEMO", raising=False)
    call_command("seed_demo")
    assert not get_user_model().objects.filter(username="demo").exists()
    monkeypatch.setenv("SEED_DEMO", "1"); monkeypatch.setenv("DEMO_PASSWORD", "pw-for-test-only")
    call_command("seed_demo")
    assert get_user_model().objects.get(username="demo").check_password("pw-for-test-only")


def test_seed_demo_disables_legacy_default_password(monkeypatch, db):
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    U = get_user_model()
    U.objects.create_user("demo", password="demo12345")
    U.objects.create_user("other", password="a-strong-custom-one")
    monkeypatch.delenv("SEED_DEMO", raising=False)
    call_command("seed_demo")
    assert not U.objects.get(username="demo").has_usable_password()
    assert U.objects.get(username="other").check_password("a-strong-custom-one")  # not a published default: untouched
    monkeypatch.setenv("SEED_DEMO", "1"); monkeypatch.setenv("DEMO_PASSWORD", "rotated-pw")
    call_command("seed_demo")
    assert U.objects.get(username="demo").check_password("rotated-pw")


def test_csv_and_workbook_budget(tmp_path, settings):
    import pytest as _p
    from core.pipeline import readers
    settings.MAX_WORKBOOK_CELLS = 50
    f = tmp_path / "big.csv"
    f.write_text("\n".join(",".join(f"v{r}{c}" for c in range(10)) for r in range(20)))
    with _p.raises(readers.Unreadable):
        list(readers.csv_sheets(str(f)))


def test_spoofed_forwarded_for_does_not_reset_login_limit(user, settings):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_USER_IP = 3
    codes = [APIClient(REMOTE_ADDR="10.7.0.1", HTTP_X_FORWARDED_FOR=f"9.9.9.{i}").post(
        "/api/v1/auth/login", {"username": "u1", "password": "bad"}, format="json").status_code for i in range(4)]
    assert codes[-1] == 429


def test_seed_demo_rotates_legacy_password_when_no_password_configured(monkeypatch, db):
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    U = get_user_model()
    U.objects.create_user("demo", password="demo12345")
    monkeypatch.setenv("SEED_DEMO", "1"); monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    call_command("seed_demo")
    u = U.objects.get(username="demo")
    assert u.has_usable_password() and not u.check_password("demo12345")


def test_known_device_exempt_from_shared_address_cap(user, settings):
    from core.views import LoginThrottle
    from rest_framework.test import APIClient
    real = APIClient(REMOTE_ADDR="10.5.0.1")
    assert real.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200
    old = LoginThrottle.THROTTLE_RATES
    LoginThrottle.THROTTLE_RATES = {**old, "login": "3/min"}
    try:
        settings.LOGIN_FAILS_PER_IP = 100
        flood = APIClient(REMOTE_ADDR="10.5.0.1")  # attacker on the same (proxy) address, many usernames
        codes = [flood.post("/api/v1/auth/login", {"username": f"x{i}", "password": "bad"}, format="json").status_code for i in range(5)]
        assert codes[-1] == 429
        real.post("/api/v1/auth/logout")
        assert real.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200
    finally:
        LoginThrottle.THROTTLE_RATES = old


def test_known_device_still_rate_limited_in_own_bucket(user):
    from core.views import LoginThrottle
    from rest_framework.test import APIClient
    real = APIClient(REMOTE_ADDR="10.6.0.1")
    assert real.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code == 200
    old = LoginThrottle.THROTTLE_RATES
    LoginThrottle.THROTTLE_RATES = {**old, "login": "3/min"}
    try:
        codes = [real.post("/api/v1/auth/login", {"username": "u1", "password": "pw12345678"}, format="json").status_code for _ in range(4)]
    finally:
        LoginThrottle.THROTTLE_RATES = old
    assert codes[-1] == 429


def test_password_spraying_capped_per_address_when_ip_is_trusted(settings, db):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_IP = 4
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}
    c = APIClient(REMOTE_ADDR="10.8.0.1", HTTP_X_FORWARDED_FOR="8.8.4.4")
    codes = [c.post("/api/v1/auth/login", {"username": f"user{i}", "password": "Spring2026!"}, format="json").status_code for i in range(5)]
    assert codes[:4] == [400] * 4 and codes[4] == 429


def test_no_cross_username_block_on_shared_proxy_address(settings, db):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_IP = 4  # NUM_PROXIES is 0: the address is the shared proxy, so no per-address bucket
    c = APIClient(REMOTE_ADDR="10.8.0.2")
    codes = [c.post("/api/v1/auth/login", {"username": f"user{i}", "password": "x"}, format="json").status_code for i in range(6)]
    assert 429 not in codes


def test_private_gateway_address_gets_higher_but_finite_cap(settings, db):
    from rest_framework.test import APIClient
    settings.LOGIN_FAILS_PER_IP, settings.LOGIN_FAILS_PER_SHARED_IP = 3, 6
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}
    c = APIClient(REMOTE_ADDR="172.18.0.1")  # Docker gateway: may be many local users
    codes = [c.post("/api/v1/auth/login", {"username": f"s{i}", "password": "x"}, format="json").status_code for i in range(8)]
    assert codes[:6] == [400] * 6 and codes[6] == 429  # above the strict cap of 3, but still finite


def test_unparseable_address_is_not_treated_as_shared():
    from core.views import _is_shared_address
    assert _is_shared_address("172.18.0.1") and _is_shared_address("127.0.0.1")
    assert not _is_shared_address("8.8.8.8") and not _is_shared_address("not-an-ip")


# ---- sign up
def _reg(c, name="newuser", pw="a-long-passphrase-9"):
    return c.post("/api/v1/auth/register", {"username": name, "password": pw}, format="json")


def test_signup_creates_account_and_signs_in(db):
    c = APIClient()
    r = _reg(c)
    assert r.status_code == 201 and r.json()["username"] == "newuser"
    assert c.get("/api/v1/auth/me").json()["username"] == "newuser"
    assert c.get("/api/v1/documents").status_code == 200  # authenticated session


def test_signup_accepts_an_email_address_as_username(db):
    r = _reg(APIClient(), "someone.new+docs@example.com")
    assert r.status_code == 201 and r.json()["username"] == "someone.new+docs@example.com"


def test_signup_rejects_taken_reserved_and_weak(user):
    from django.contrib.auth import get_user_model
    get_user_model().objects.create_user("Taken_Name", password="pw12345678")
    c = APIClient()
    assert "taken" in str(_reg(c, "taken_name").json())    # case-insensitive duplicate
    assert _reg(c, "Admin").status_code == 400              # reserved
    assert _reg(c, "ab").status_code == 400                 # too short
    assert _reg(c, "bad name!").status_code == 400          # characters
    assert _reg(c, "fresh1", "short").status_code == 400    # too short password
    assert _reg(c, "fresh2", "1234567890").status_code == 400  # numeric / common
    assert _reg(c, "samplename1", "samplename1x").status_code == 400  # similar to username


def test_signup_requires_csrf_and_can_be_disabled(db, settings):
    c = APIClient(enforce_csrf_checks=True)
    assert _reg(c).status_code == 403
    settings.SIGNUP_ENABLED = False
    assert _reg(APIClient()).status_code == 404
    assert APIClient().get("/api/v1/auth/me").json()["signup_enabled"] is False


def test_signup_cap_counts_only_created_accounts(db, settings):
    settings.SIGNUP_MAX_PER_SHARED_HOUR = settings.SIGNUP_MAX_PER_HOUR = 3  # test client address is loopback (shared)
    for _ in range(6):  # rejected requests must not use up the allowance
        assert _reg(APIClient(), "ab").status_code == 400
    codes = [_reg(APIClient(), f"person{i}").status_code for i in range(5)]
    assert codes[:3] == [201, 201, 201] and codes[3:] == [429, 429]


def test_signup_is_closed_by_default(db):
    from importlib import reload
    import os
    import config.settings as cfg
    old = os.environ.pop("SIGNUP_ENABLED", None)
    try:
        assert reload(cfg).SIGNUP_ENABLED is False
    finally:
        if old is not None:
            os.environ["SIGNUP_ENABLED"] = old
        reload(cfg)
