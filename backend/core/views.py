import io
import json
import logging
from decimal import Decimal

import redis
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.postgres.search import SearchHeadline, SearchQuery, SearchRank
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.http import FileResponse, HttpResponse
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from pgvector.django import CosineDistance
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes, throttle_classes
from rest_framework.parsers import JSONParser
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle
from rest_framework.views import APIView

from . import comparison as cmp
from . import indexing, validation
from .errors import Conflict
from .models import (Batch, Chunk, Comparison, ComparisonMatch, Correction, Document, ManualPairing, Record,
                     SourceUnit, ValidationIssue, LineItem)
from .pipeline import files
from .pipeline.norm import (fmt_amount, norm_invoice_number, norm_party, normalize_currency, parse_amount, parse_date)
from .tasks import process_document, recompute_comparison

log = logging.getLogger(__name__)
EDITABLE = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


# ------------------------------------------------------------------ helpers
def own_docs(request):
    return Document.objects.filter(owner=request.user)


def doc_or_404(request, pk):
    try:
        return own_docs(request).get(pk=pk)
    except Document.DoesNotExist:
        raise NotFound("Document not found.")


def record_or_404(request, pk):
    try:
        return Record.objects.select_related("document").get(pk=pk, document__owner=request.user)
    except Record.DoesNotExist:
        raise NotFound("Record not found.")


def comp_or_404(request, pk):
    try:
        return Comparison.objects.select_related("left", "right").get(pk=pk, owner=request.user)
    except Comparison.DoesNotExist:
        raise NotFound("Comparison not found.")


def ser_doc(d: Document):
    return {"id": str(d.id), "batch_id": str(d.batch_id), "filename": d.original_filename, "type": d.detected_type,
            "size": d.size, "sha256": d.sha256, "status": d.status, "stage": d.stage, "total_units": d.total_units,
            "completed_units": d.completed_units, "failed_units": d.failed_units, "warnings": d.warnings,
            "failure_reason": d.failure_reason, "review_status": d.review_status, "attempts": d.attempts,
            "duplicate_of": str(d.exact_duplicate_of_id) if d.exact_duplicate_of_id else None,
            "created_at": d.created_at, "updated_at": d.updated_at,
            "started_at": d.processing_started_at, "finished_at": d.processing_finished_at}


def ser_issue(i: ValidationIssue):
    return {"id": i.id, "record_id": i.record_id, "rule_code": i.rule_code, "severity": i.severity, "field": i.field,
            "expected": i.expected, "observed": i.observed, "reason": i.reason, "source_refs": i.source_refs}


def ser_record(r: Record, issues=None):
    return {"id": r.id, "document_id": str(r.document_id), "ordinal": r.ordinal, "version": r.version,
            **{f: getattr(r, f) for f in EDITABLE}, "original_values": r.original_values, "evidence": r.evidence,
            "uncertain_fields": r.uncertain_fields, "source_pages": r.source_pages, "boundary_uncertain": r.boundary_uncertain,
            "review_status": r.review_status, "prompt_version": r.prompt_version, "model": r.model_name, "mode": r.mode,
            "line_items": [{"id": i.id, "position": i.position, "description": i.description, "quantity": i.quantity,
                            "unit_price": i.unit_price, "amount": i.amount, "source_ref": i.source_ref} for i in r.line_items.all()],
            "issues": [ser_issue(i) for i in (issues if issues is not None else r.issues.all())]}


class Page(PageNumberPagination):
    page_size_query_param = "page_size"
    max_page_size = 100


# ------------------------------------------------------------------ health / auth
@api_view(["GET"])
@permission_classes([AllowAny])
@authentication_classes([])
@throttle_classes([])
def health(request):
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([AllowAny])
@authentication_classes([])
@throttle_classes([])
def ready(request):
    checks = {}
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "down"
    try:
        redis.Redis.from_url(settings.REDIS_URL).ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "down"
    from .pipeline import llm
    checks["llm"] = "configured" if llm.configured() else "not_configured"
    checks["extraction_mode"] = settings.EXTRACTION_MODE
    ok = checks["database"] == "ok" and checks["redis"] == "ok"
    return Response(checks, status=200 if ok else 503)


DEVICE_COOKIE = "known_device"


def _is_shared_address(ip):
    """Private, loopback or link-local addresses (e.g. a Docker gateway) can stand for many users at once.
    Unparseable values are NOT treated as shared, so they get the normal (strict) cap."""
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a.is_link_local


class LoginThrottle(SimpleRateThrottle):
    """Coarse per-address cap on sign-in requests. Behind the bundled proxy every user shares one address, so the
    rate is generous (THROTTLE_LOGIN). Browsers with a valid known_device cookie are counted in their own bucket,
    keyed on the username (a new token is issued on every sign-in), so floods on the shared address do not
    affect them but they are still rate-limited. Failure limits in LoginFailureLimiter do the brute-force protection."""
    scope = "login"

    def get_cache_key(self, request, view):
        try:
            name = str(request.data.get("username") or "").strip().lower()[:150]
        except Exception:
            name = ""
        ident = f"dev:{name}" if name and known_device_token(request, name) else self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


def known_device_token(request, name):
    """Token from a valid signed known_device cookie issued to `name`, else None."""
    from django.core import signing
    raw = request.COOKIES.get(DEVICE_COOKIE)
    if not raw:
        return None
    try:
        owner, token = signing.loads(raw, salt="login-device", max_age=settings.LOGIN_DEVICE_MAX_AGE_S).split(":", 1)
    except (signing.BadSignature, ValueError):
        return None
    return token if owner == name else None


class LoginFailureLimiter:
    """Counts FAILED logins only (after the CSRF check), so normal use never fills a bucket.
    - A browser that signed in before carries a signed `known_device` cookie for that username; its failures are
      counted in its own bucket, so an attacker cannot lock a real user out of a browser they already used.
    - Other requests: strict bucket on username + client IP (LOGIN_FAILS_PER_USER_IP per window) plus a
      username-wide backstop (LOGIN_FAILS_PER_USER) against distributed guessing, plus a per-address cap across
      all usernames (LOGIN_FAILS_PER_IP) against password spraying (a higher LOGIN_FAILS_PER_SHARED_IP for private addresses), applied when NUM_PROXIES > 0.
    The client IP only reflects X-Forwarded-For when NUM_PROXIES is set; set it only behind a proxy that
    overwrites that header (the bundled Next.js proxy passes it through, so it is not trusted by default)."""

    def __init__(self, request):
        from django.core.cache import cache
        self.cache = cache
        self.name = str(request.data.get("username") or "").strip().lower()[:150]
        dev = known_device_token(request, self.name)
        if dev:
            self.keys = {f"loginfail:u:{self.name}:dev:{dev}": settings.LOGIN_FAILS_PER_USER_IP}
        else:
            ip = LoginThrottle().get_ident(request)
            self.keys = {f"loginfail:u:{self.name}:ip:{ip}": settings.LOGIN_FAILS_PER_USER_IP,
                         f"loginfail:u:{self.name}": settings.LOGIN_FAILS_PER_USER}
            if settings.REST_FRAMEWORK.get("NUM_PROXIES"):
                # Spraying many usernames from one address. A private/gateway address (local Docker) may be many
                # real users, so it gets a higher but still finite cap instead of the strict public-address cap.
                self.keys[f"loginfail:ip:{ip}"] = (settings.LOGIN_FAILS_PER_SHARED_IP if _is_shared_address(ip)
                                                    else settings.LOGIN_FAILS_PER_IP)

    def blocked(self):
        return any((self.cache.get(k) or 0) >= limit for k, limit in self.keys.items())

    def fail(self):
        for k in self.keys:
            if not self.cache.add(k, 1, settings.LOGIN_FAIL_WINDOW_S):
                try:
                    self.cache.incr(k)
                except ValueError:
                    self.cache.set(k, 1, settings.LOGIN_FAIL_WINDOW_S)

    def success(self, response):
        import secrets
        from django.core import signing
        self.cache.delete(next(iter(self.keys)))
        value = signing.dumps(f"{self.name}:{secrets.token_urlsafe(12)}", salt="login-device")
        response.set_cookie(DEVICE_COOKIE, value, max_age=settings.LOGIN_DEVICE_MAX_AGE_S, httponly=True,
                            samesite="Lax", secure=settings.SESSION_COOKIE_SECURE)
        return response


def enforce_csrf(request):
    """Login is anonymous, so DRF would skip CSRF; check it explicitly."""
    from django.middleware.csrf import CsrfViewMiddleware
    reason = CsrfViewMiddleware(lambda r: None).process_view(request._request, None, (), {})
    if reason is not None:
        from rest_framework.exceptions import PermissionDenied
        raise PermissionDenied("CSRF check failed.")


@api_view(["POST"])
@parser_classes([JSONParser])
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
def login_view(request):
    enforce_csrf(request)
    limiter = LoginFailureLimiter(request)
    if limiter.blocked():
        from rest_framework.exceptions import Throttled
        raise Throttled(wait=settings.LOGIN_FAIL_WINDOW_S, detail="Too many failed sign-in attempts. Try again later.")
    user = authenticate(request, username=request.data.get("username"), password=request.data.get("password"))
    if not user:
        limiter.fail()
        raise ValidationError({"detail": "Invalid username or password."})
    login(request, user)
    return limiter.success(Response({"username": user.username, "csrf": get_token(request)}))


class SignupThrottle(SimpleRateThrottle):
    """Generous per-address cap on raw sign-up requests (THROTTLE_SIGNUP). The strict cap on accounts actually created
    is applied in register_view, so rejected or invalid requests never use up anyone's allowance."""
    scope = "signup"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


RESERVED_USERNAMES = {"admin", "administrator", "root", "system", "support", "staff", "demo", "other", "api", "null"}


@api_view(["POST"])
@parser_classes([JSONParser])
@permission_classes([AllowAny])
@throttle_classes([SignupThrottle])
def register_view(request):
    """Self-service account creation. CSRF-protected, rate-limited, password checked by Django's validators."""
    import re
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError as DjangoValidationError
    from django.db import IntegrityError
    if not settings.SIGNUP_ENABLED:
        raise NotFound("Sign up is turned off on this server.")
    enforce_csrf(request)
    from django.core.cache import cache
    ip = SignupThrottle().get_ident(request)
    created_key = f"signup:created:{ip}"
    limit = settings.SIGNUP_MAX_PER_SHARED_HOUR if _is_shared_address(ip) else settings.SIGNUP_MAX_PER_HOUR
    if (cache.get(created_key) or 0) >= limit:
        from rest_framework.exceptions import Throttled
        raise Throttled(wait=3600, detail="Too many accounts were created from this network. Try again later.")
    username = str(request.data.get("username") or "").strip()
    password = request.data.get("password")
    errors = {}
    if not re.fullmatch(r"[A-Za-z0-9_.@+-]{3,64}", username):
        errors["username"] = ["Use 3-64 characters: letters, numbers and . _ - @ + (an email address works)."]
    elif username.lower() in RESERVED_USERNAMES:
        errors["username"] = ["That username is reserved. Choose another."]
    User = get_user_model()
    if "username" not in errors and User.objects.filter(username__iexact=username).exists():
        errors["username"] = ["That username is taken."]
    if not isinstance(password, str) or not password:
        errors["password"] = ["Enter a password."]
    else:
        try:
            validate_password(password, user=User(username=username))
        except DjangoValidationError as e:
            errors["password"] = list(e.messages)
    if errors:
        raise ValidationError(errors)
    try:
        with transaction.atomic():
            User.objects.create_user(username=username, password=password)
    except IntegrityError:
        raise ValidationError({"username": ["That username is taken."]})
    if not cache.add(created_key, 1, 3600):  # count only accounts that were really created
        try:
            cache.incr(created_key)
        except ValueError:
            cache.set(created_key, 1, 3600)
    user = authenticate(request, username=username, password=password)
    login(request, user)
    response = Response({"username": user.username, "csrf": get_token(request)}, status=status.HTTP_201_CREATED)
    return LoginFailureLimiter(request).success(response)


@api_view(["POST"])
def logout_view(request):
    logout(request)
    return Response(status=204)


@api_view(["GET"])
@permission_classes([AllowAny])
@authentication_classes([])
def me_view(request):
    from django.contrib.auth import get_user
    user = get_user(request)
    get_token(request)  # sets the csrf cookie
    if not user.is_authenticated:
        return Response({"authenticated": False, "signup_enabled": settings.SIGNUP_ENABLED}, status=200)
    return Response({"authenticated": True, "username": user.username, "csrf": get_token(request)})


# ------------------------------------------------------------------ documents
class UploadThrottle(ScopedRateThrottle):
    scope_attr = "throttle_scope"


class DocumentsView(APIView):
    throttle_scope = "upload"
    parser_classes = []  # set below to allow multipart

    def get_throttles(self):
        return [UploadThrottle()] if self.request.method == "POST" else super().get_throttles()

    def post(self, request):
        uploads = request.FILES.getlist("files")
        if not uploads:
            raise ValidationError({"files": "No files provided. Send multipart field 'files'."})
        if len(uploads) > settings.MAX_BATCH_FILES:
            raise ValidationError({"files": f"At most {settings.MAX_BATCH_FILES} files per batch."})
        batch = Batch.objects.create(owner=request.user)
        results, to_queue = [], []
        for up in uploads:
            name = (up.name or "file")[:500]
            try:
                key, sha, size, kind = files.store_stream(up.chunks(), name)
            except files.Rejected as e:
                d = Document.objects.create(batch=batch, owner=request.user, original_filename=name, status=Document.Status.REJECTED,
                                            stage="rejected", failure_reason=str(e), size=up.size or 0)
                results.append({"filename": name, "accepted": False, "document_id": str(d.id), "reason": str(e)})
                continue
            dup = Document.objects.filter(owner=request.user, sha256=sha).exclude(status="rejected").order_by("created_at").first()
            d = Document.objects.create(batch=batch, owner=request.user, original_filename=name, storage_key=key, sha256=sha,
                                        size=size, detected_type=kind, exact_duplicate_of=dup)
            to_queue.append(d.id)
            results.append({"filename": name, "accepted": True, "document_id": str(d.id), "type": kind,
                            "duplicate_of": str(dup.id) if dup else None, "reason": None})
        for did in to_queue:
            transaction.on_commit(lambda did=did: process_document.delay(str(did)))
        return Response({"batch_id": str(batch.id), "accepted": len(to_queue), "rejected": len(results) - len(to_queue),
                         "files": results}, status=202)

    def get(self, request):
        qs = filtered_documents(request)
        page = Page()
        rows = page.paginate_queryset(qs.order_by("-created_at"), request)
        return page.get_paginated_response([ser_doc(d) for d in rows])


from rest_framework.parsers import FormParser, JSONParser, MultiPartParser  # noqa: E402
DocumentsView.parser_classes = [MultiPartParser, FormParser, JSONParser]


def filtered_documents(request):
    p = request.query_params
    qs = own_docs(request)
    for k, f in (("status", "status"), ("review_status", "review_status"), ("file_type", "detected_type"), ("batch", "batch_id")):
        if p.get(k):
            qs = qs.filter(**{f: p[k]})
    if p.get("filename"):
        qs = qs.filter(original_filename__icontains=p["filename"])
    rq = Record.objects.filter(document=OuterRef("pk"))
    use = False
    if p.get("supplier"):
        rq, use = rq.filter(supplier_norm__contains=norm_party(p["supplier"])), True
    if p.get("customer"):
        rq, use = rq.filter(customer_name__icontains=p["customer"]), True
    if p.get("invoice_number"):
        rq, use = rq.filter(invoice_number_norm=norm_invoice_number(p["invoice_number"])), True
    if p.get("date_from"):
        rq, use = rq.filter(invoice_date__gte=p["date_from"]), True
    if p.get("date_to"):
        rq, use = rq.filter(invoice_date__lte=p["date_to"]), True
    if p.get("currency"):
        rq, use = rq.filter(currency=p["currency"].upper()), True
    for key, op in (("min_amount", "gte"), ("max_amount", "lte")):
        if p.get(key):
            a = parse_amount(p[key])
            if a is None:
                raise ValidationError({key: "Not a number."})
            rq, use = rq.filter(**{f"total_num__{op}": a}), True
    if use:
        qs = qs.filter(Exists(rq))
    return qs


class BatchView(APIView):
    def get(self, request, pk):
        try:
            b = Batch.objects.get(pk=pk, owner=request.user)
        except Batch.DoesNotExist:
            raise NotFound("Batch not found.")
        docs = list(b.documents.all())
        agg = {s: sum(1 for d in docs if d.status == s) for s in {d.status for d in docs}}
        done = all(d.status in ("completed", "partial", "failed", "rejected") for d in docs)
        tu, cu = sum(d.total_units for d in docs), sum(d.completed_units + d.failed_units for d in docs)
        return Response({"id": str(b.id), "created_at": b.created_at, "finished": done, "counts": agg,
                         "total_units": tu, "processed_units": cu, "documents": [ser_doc(d) for d in docs]})


class DocStatusView(APIView):
    def get(self, request, pk):
        d = doc_or_404(request, pk)
        out = ser_doc(d)
        out["attempt_history"] = [{"attempt": a.attempt_no, "stage": a.stage, "status": a.status, "error": a.error,
                                   "started_at": a.started_at, "finished_at": a.finished_at} for a in d.job_attempts.all()]
        out["failed_unit_details"] = [{"kind": u.kind, "index": u.index, "error": u.error} for u in d.units.filter(ok=False)]
        out["unit_warnings"] = [{"kind": u.kind, "index": u.index, "warnings": u.warnings, "confidence": u.confidence}
                                for u in d.units.exclude(warnings=[])[:200]]
        return Response(out)


class DocResultsView(APIView):
    def get(self, request, pk):
        d = doc_or_404(request, pk)
        recs = d.records.prefetch_related("line_items", "issues")
        doc_issues = d.issues.filter(record__isnull=True)
        return Response({"document": ser_doc(d), "records": [ser_record(r) for r in recs],
                         "document_issues": [ser_issue(i) for i in doc_issues],
                         "units": [{"kind": u.kind, "index": u.index, "label": u.label, "method": u.method,
                                    "confidence": u.confidence, "ok": u.ok, "warnings": u.warnings} for u in d.units.defer("text", "data")][:2000]})


class DocSourceView(APIView):
    """Original file, a rendered page preview (?page=N), or sheet rows (?sheet=N)."""
    def get(self, request, pk):
        d = doc_or_404(request, pk)
        if not d.storage_key:
            raise NotFound("No stored file for this document.")
        path = files.storage_path(d.storage_key)
        p = request.query_params
        try:
            n_sheet = int(p["sheet"]) if p.get("sheet") else None
            n_page = int(p["page"]) if p.get("page") else None
        except ValueError:
            raise ValidationError({"detail": "page and sheet must be integers."})
        if p.get("sheet"):
            u = d.units.filter(kind="sheet", index=n_sheet).first()
            if not u:
                raise NotFound("Sheet not found.")
            return Response({"sheet": u.label, "rows": (u.data or [])[: int(p.get("limit", 500))]})
        if p.get("page"):
            n = n_page
            from PIL import Image
            if d.detected_type == "pdf":
                import fitz
                doc = fitz.open(str(path))
                try:
                    if not 1 <= n <= doc.page_count:
                        raise NotFound("Page out of range.")
                    pg = doc[n - 1]
                    dpi = 100
                    while dpi > 20 and int(pg.rect.width / 72 * dpi) * int(pg.rect.height / 72 * dpi) > settings.MAX_IMAGE_PIXELS // 4:
                        dpi = dpi // 2  # huge page sizes get a smaller preview instead of a huge bitmap
                    if int(pg.rect.width / 72 * dpi) * int(pg.rect.height / 72 * dpi) > settings.MAX_IMAGE_PIXELS // 4:
                        raise ValidationError({"page": "Page is too large to preview."})
                    pix = pg.get_pixmap(dpi=dpi, alpha=False)
                    data = pix.tobytes("png")
                finally:
                    doc.close()
            elif d.detected_type in ("jpg", "png", "tiff"):
                im = Image.open(path)
                try:
                    im.seek(n - 1)
                except (EOFError, ValueError):
                    raise NotFound("Page out of range.")
                if im.width * im.height > settings.MAX_IMAGE_PIXELS:
                    raise ValidationError({"page": "Image is too large to preview."})
                im.thumbnail((1400, 1400))
                buf = io.BytesIO(); im.convert("RGB").save(buf, "PNG"); data = buf.getvalue()
            else:
                raise ValidationError({"page": "Page previews are only available for PDFs and images."})
            resp = HttpResponse(data, content_type="image/png")
            resp["X-Content-Type-Options"] = "nosniff"
            return resp
        ctype = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png", "tiff": "image/tiff",
                 "xlsx": "application/octet-stream", "xls": "application/octet-stream", "csv": "text/csv"}[d.detected_type]
        resp = FileResponse(open(path, "rb"), content_type=ctype)
        resp["Content-Disposition"] = 'attachment; filename="%s"' % d.original_filename.replace('"', "").replace("\n", "")[:200]
        resp["X-Content-Type-Options"] = "nosniff"
        return resp


class DocRetryView(APIView):
    @transaction.atomic
    def post(self, request, pk):
        try:
            d = own_docs(request).select_for_update().get(pk=pk)
        except Document.DoesNotExist:
            raise NotFound("Document not found.")
        if d.status in (Document.Status.QUEUED, Document.Status.PROCESSING):
            raise Conflict("Document is already queued or processing.")
        if d.status == Document.Status.REJECTED:
            raise Conflict("Rejected files cannot be retried; upload a corrected file.")
        if d.status == Document.Status.COMPLETED:
            raise Conflict("Document completed successfully; nothing to retry.")
        d.units.filter(ok=False).delete()  # failed units are redone; successful ones stay checkpointed
        d.status, d.stage, d.failure_reason, d.failed_units = Document.Status.QUEUED, "queued", "", 0
        d.save()
        transaction.on_commit(lambda: process_document.delay(str(d.id)))
        return Response({"id": str(d.id), "status": d.status}, status=202)


class DocReviewView(APIView):
    def post(self, request, pk):
        d = doc_or_404(request, pk)
        st = request.data.get("status", "resolved")
        if st not in ("resolved", "pending"):
            raise ValidationError({"status": "Use 'resolved' or 'pending'."})
        d.records.update(review_status=Record.Review.RESOLVED if st == "resolved" else Record.Review.PENDING)
        d.review_status = st
        d.save(update_fields=["review_status", "updated_at"])
        return Response(ser_doc(d))


# ------------------------------------------------------------------ records
def _parse_changes(data):
    changes = data.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ValidationError({"changes": "Provide an object of field changes."})
    errs, clean = {}, {}
    for f, v in changes.items():
        if f == "line_items":
            if not isinstance(v, list):
                errs[f] = "Must be a list."
                continue
            items = []
            for i, it in enumerate(v):
                row = {"description": (it.get("description") or None)}
                for k in ("quantity", "unit_price", "amount"):
                    raw = it.get(k)
                    if raw in (None, ""):
                        row[k] = None
                    else:
                        d = parse_amount(raw)
                        if d is None:
                            errs[f"line_items[{i}].{k}"] = f"'{raw}' is not a valid number."
                        row[k] = fmt_amount(d)
                items.append(row)
            clean[f] = items
        elif f in EDITABLE:
            if v in (None, ""):
                clean[f] = None
            elif f in ("subtotal", "tax", "total"):
                d = parse_amount(v)
                if d is None:
                    errs[f] = f"'{v}' is not a valid number."
                clean[f] = fmt_amount(d)
            elif f == "invoice_date":
                iso = parse_date(v)
                if not iso:
                    errs[f] = "Use an unambiguous date (YYYY-MM-DD)."
                clean[f] = iso
            elif f == "currency":
                c = normalize_currency(v)
                if not c:
                    errs[f] = "Use a 3-letter ISO currency code."
                clean[f] = c
            else:
                clean[f] = str(v).strip()[:300]
        else:
            errs[f] = "Field is not editable."
    if errs:
        raise ValidationError(errs)
    return clean


class RecordView(APIView):
    def get(self, request, pk):
        return Response(ser_record(record_or_404(request, pk)))

    @transaction.atomic
    def patch(self, request, pk):
        r0 = record_or_404(request, pk)
        r = Record.objects.select_for_update().get(pk=r0.pk)
        ver = request.data.get("version")
        if ver is None:
            raise ValidationError({"version": "Required: the record version you are editing."})
        if int(ver) != r.version:
            raise Conflict(f"Record was modified (current version {r.version}). Reload and re-apply your edit.")
        changes = _parse_changes(request.data)
        log_rows = []
        for f, new in changes.items():
            if f == "line_items":
                old = list(r.line_items.values("description", "quantity", "unit_price", "amount"))
                if old != new:
                    r.line_items.all().delete()
                    LineItem.objects.bulk_create([LineItem(record=r, position=i, source_ref="manual", **row) for i, row in enumerate(new)])
                    log_rows.append(("line_items", json.dumps(old), json.dumps(new)))
            elif getattr(r, f) != new:
                log_rows.append((f, getattr(r, f), new))
                setattr(r, f, new)
                if f in r.uncertain_fields:
                    r.uncertain_fields = [x for x in r.uncertain_fields if x != f]
        if not log_rows:
            return Response(ser_record(r))
        r.version += 1
        validation.sync_record_keys(r)
        r.save()
        Correction.objects.bulk_create([Correction(record=r, actor=request.user, field=f, old_value=o, new_value=n,
                                                   record_version=r.version) for f, o, n in log_rows])
        _, needs = validation.run_validation(r)
        r.review_status = Record.Review.PENDING if needs else (Record.Review.RESOLVED if r.review_status == "pending" else r.review_status)
        r.save(update_fields=["review_status"])
        validation.refresh_document_review(r.document)
        _reindex_record(r)
        cmp.mark_stale([r.document_id])
        return Response(ser_record(r))


def _reindex_record(r: Record):
    Chunk.objects.filter(record=r).delete()
    c = Chunk.objects.create(document=r.document, record=r, ref="record", text=indexing.record_summary(r))
    try:
        c.embedding = indexing.embed([c.text])[0]
        c.save(update_fields=["embedding"])
    except indexing.EmbeddingsUnavailable:
        pass


class RecordHistoryView(APIView):
    def get(self, request, pk):
        r = record_or_404(request, pk)
        return Response({"record_id": r.id, "current_version": r.version, "original_extraction": r.extracted,
                         "original_values": r.original_values, "prompt_version": r.prompt_version, "model": r.model_name,
                         "mode": r.mode,
                         "corrections": [{"id": c.id, "actor": c.actor.username if c.actor else None, "field": c.field,
                                          "old_value": c.old_value, "new_value": c.new_value, "version": c.record_version,
                                          "at": c.created_at} for c in r.corrections.select_related("actor")]})


class RecordReviewView(APIView):
    def post(self, request, pk):
        r = record_or_404(request, pk)
        st = request.data.get("status", "resolved")
        if st not in ("resolved", "pending"):
            raise ValidationError({"status": "Use 'resolved' or 'pending'."})
        r.review_status = st
        r.save(update_fields=["review_status", "updated_at"])
        validation.refresh_document_review(r.document)
        return Response(ser_record(r))


class ReviewQueueView(APIView):
    def get(self, request):
        qs = Record.objects.filter(document__owner=request.user, review_status="pending").select_related("document") \
            .annotate(n_err=Exists(ValidationIssue.objects.filter(record=OuterRef("pk"), severity="error")))
        page = Page()
        rows = page.paginate_queryset(qs.order_by("-n_err", "-created_at"), request)
        out = []
        for r in rows:
            iss = list(r.issues.all())
            out.append({"record_id": r.id, "document_id": str(r.document_id), "filename": r.document.original_filename,
                        "invoice_number": r.invoice_number, "supplier_name": r.supplier_name, "total": r.total,
                        "currency": r.currency, "errors": sum(i.severity == "error" for i in iss),
                        "warnings": sum(i.severity == "warning" for i in iss), "reasons": [i.rule_code for i in iss][:6]})
        return page.get_paginated_response(out)


# ------------------------------------------------------------------ search
class SearchView(APIView):
    def get(self, request):
        q = (request.query_params.get("q") or "").strip()
        mode = request.query_params.get("mode", "keyword")
        if mode not in ("keyword", "semantic", "hybrid"):
            raise ValidationError({"mode": "Use keyword, semantic or hybrid."})
        if not q:
            raise ValidationError({"q": "Query is required."})
        allowed = filtered_documents(request).values_list("id", flat=True)
        notes = []
        kw, sem = [], []
        if mode in ("keyword", "hybrid"):
            kw = self.keyword(request, q, allowed)
        sem_ok = True
        if mode in ("semantic", "hybrid"):
            try:
                sem = self.semantic(q, allowed)
            except indexing.EmbeddingsUnavailable as e:
                sem_ok = False
                notes.append(f"Semantic search unavailable: {e}")
                if mode == "semantic":
                    return Response({"mode": mode, "semantic_available": False, "message": notes[0], "results": [], "count": 0}, status=503)
        if mode == "hybrid":
            hits = self.rrf(kw, sem)
        else:
            hits = kw or sem
        docs = {str(d.id): d for d in Document.objects.filter(id__in=[h["document_id"] for h in hits])}
        results = []
        for h in hits[: int(request.query_params.get("limit", 20))]:
            d = docs.get(h["document_id"])
            if not d:
                continue
            h.update(filename=d.original_filename, type=d.detected_type, status=d.status, review_status=d.review_status,
                     source_url=f"/api/v1/documents/{d.id}/source" + (f"?page={h['page']}" if h.get("page") else ""))
            results.append(h)
        return Response({"mode": mode, "semantic_available": sem_ok, "notes": notes, "count": len(results), "results": results})

    def keyword(self, request, q, allowed):
        hits = {}
        norm = norm_invoice_number(q)
        recs = Record.objects.filter(document__in=allowed).filter(
            Q(invoice_number_norm=norm) | Q(supplier_name__icontains=q) | Q(customer_name__icontains=q) | Q(invoice_number__icontains=q))
        for r in recs.select_related("document")[:100]:
            exact = r.invoice_number_norm == norm and norm != ""
            hits.setdefault(str(r.document_id), {"document_id": str(r.document_id), "record_id": r.id, "score": 0.0,
                                                 "snippet": f"Invoice {r.invoice_number} · {r.supplier_name} · {r.total} {r.currency or ''}",
                                                 "ref": "record", "match": "exact_identifier" if exact else "field"})
            hits[str(r.document_id)]["score"] = max(hits[str(r.document_id)]["score"], 10.0 if exact else 5.0)
        sq = SearchQuery(q, config="simple", search_type="websearch")
        units = (SourceUnit.objects.filter(document__in=allowed, search=sq)
                 .annotate(rank=SearchRank("search", sq), snip=SearchHeadline("text", sq, config="simple", max_words=30, min_words=10))
                 .order_by("-rank")[:100])
        for u in units:
            key = str(u.document_id)
            if key not in hits or hits[key]["score"] < u.rank:
                if key in hits and hits[key]["score"] >= 5.0:
                    continue
                hits[key] = {"document_id": key, "score": float(u.rank), "snippet": u.snip, "ref": f"{u.kind} {u.index}",
                             "page": u.index if u.kind == "page" else None, "match": "text"}
        return sorted(hits.values(), key=lambda h: -h["score"])

    def semantic(self, q, allowed):
        vec = indexing.embed([q])[0]
        qs = (Chunk.objects.filter(document__in=allowed, is_current=True, embedding__isnull=False)
              .annotate(dist=CosineDistance("embedding", vec)).order_by("dist")[:60])
        hits = {}
        for c in qs:
            key = str(c.document_id)
            if key in hits:
                continue  # deduplicate: best chunk per document
            page = int(c.ref[1:]) if c.ref.startswith("p") and c.ref[1:].isdigit() else None
            hits[key] = {"document_id": key, "record_id": c.record_id, "score": float(1 - c.dist), "snippet": c.text[:240],
                         "ref": c.ref, "page": page, "match": "semantic"}
        return list(hits.values())

    @staticmethod
    def rrf(a, b, k=60):
        score, data = {}, {}
        for lst in (a, b):
            for rank, h in enumerate(lst):
                score[h["document_id"]] = score.get(h["document_id"], 0) + 1 / (k + rank + 1)
                data.setdefault(h["document_id"], h)
        out = []
        for key, s in sorted(score.items(), key=lambda kv: -kv[1]):
            h = dict(data[key]); h["score"] = s; h["match"] = "hybrid"; out.append(h)
        return out


# ------------------------------------------------------------------ comparisons
def ser_comparison(c: Comparison, version=None, with_matches=True):
    v = version or c.version
    out = {"id": str(c.id), "kind": c.kind, "status": c.status, "version": c.version, "stale": c.stale,
           "left_document": {"id": str(c.left_id), "filename": c.left.original_filename, "type": c.left.detected_type},
           "right_document": {"id": str(c.right_id), "filename": c.right.original_filename, "type": c.right.detected_type},
           "summary": c.summary, "error": c.error, "created_at": c.created_at, "computed_at": c.computed_at}
    if with_matches:
        out["shown_version"] = v
        out["matches"] = [{"id": m.id, "status": m.status, "manual": m.manual, "left_record_id": m.left_record_id,
                           "right_record_id": m.right_record_id, "differences": m.differences, "candidates": m.candidates,
                           "left": m.left_snapshot, "right": m.right_snapshot}
                          for m in c.matches.filter(version=v)]
    return out


class ComparisonsView(APIView):
    def get(self, request):
        page = Page()
        rows = page.paginate_queryset(Comparison.objects.filter(owner=request.user).select_related("left", "right"), request)
        return page.get_paginated_response([ser_comparison(c, with_matches=False) for c in rows])

    def post(self, request):
        try:
            left = own_docs(request).get(pk=request.data.get("left_document"))
            right = own_docs(request).get(pk=request.data.get("right_document"))
        except (Document.DoesNotExist, ValueError, ValidationError):
            raise NotFound("Both documents must exist and belong to you.")
        if left.pk == right.pk:
            raise ValidationError({"right_document": "Choose two different sources."})
        for d in (left, right):
            if d.status not in ("completed", "partial") or not d.records.exists():
                raise ValidationError({"detail": f"'{d.original_filename}' has no processed records yet."})
        c = Comparison.objects.create(owner=request.user, left=left, right=right, kind=cmp.kind_of(left, right))
        transaction.on_commit(lambda: recompute_comparison.delay(str(c.id)))
        return Response(ser_comparison(c, with_matches=False), status=202)


class ComparisonView(APIView):
    def get(self, request, pk):
        c = comp_or_404(request, pk)
        v = request.query_params.get("version")
        return Response(ser_comparison(c, int(v) if v else None))


class ComparisonMatchesView(APIView):
    def patch(self, request, pk):
        c = comp_or_404(request, pk)
        pairs = request.data.get("pairings")
        if not isinstance(pairs, list) or not pairs:
            raise ValidationError({"pairings": "Provide a list of {left_record, right_record|null}."})
        lids = set(Record.objects.filter(document=c.left).values_list("id", flat=True))
        rids = set(Record.objects.filter(document=c.right).values_list("id", flat=True))
        with transaction.atomic():
            for p in pairs:
                l, r = p.get("left_record"), p.get("right_record")
                if l not in lids or (r is not None and r not in rids):
                    raise ValidationError({"pairings": "Records must belong to the two compared documents."})
                ManualPairing.objects.update_or_create(comparison=c, left_record_id=l, defaults={"right_record_id": r})
            c.status = "queued"; c.save(update_fields=["status"])
            transaction.on_commit(lambda: recompute_comparison.delay(str(c.id)))
        return Response(ser_comparison(c, with_matches=False), status=202)


class ComparisonRecomputeView(APIView):
    def post(self, request, pk):
        c = comp_or_404(request, pk)
        c.status = "queued"; c.save(update_fields=["status"])
        transaction.on_commit(lambda: recompute_comparison.delay(str(c.id)))
        return Response(ser_comparison(c, with_matches=False), status=202)
