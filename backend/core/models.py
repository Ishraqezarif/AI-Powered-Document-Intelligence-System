import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from pgvector.django import HnswIndex, VectorField

User = get_user_model()


class Batch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="batches")
    created_at = models.DateTimeField(auto_now_add=True)


class Document(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued"
        PROCESSING = "processing"
        COMPLETED = "completed"
        PARTIAL = "partial"  # some units/records failed; usable but incomplete
        FAILED = "failed"
        REJECTED = "rejected"

    class Review(models.TextChoices):
        NONE = "not_required"
        PENDING = "pending"
        RESOLVED = "resolved"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name="documents")
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="documents")
    original_filename = models.CharField(max_length=500)
    storage_key = models.CharField(max_length=100, blank=True)  # safe generated key, never user input
    sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    size = models.BigIntegerField(default=0)
    detected_type = models.CharField(max_length=20, blank=True)  # pdf|jpg|png|tiff|xlsx|xls|csv
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED, db_index=True)
    stage = models.CharField(max_length=30, default="queued")
    total_units = models.IntegerField(default=0)
    completed_units = models.IntegerField(default=0)
    failed_units = models.IntegerField(default=0)
    warnings = models.JSONField(default=list)
    failure_reason = models.TextField(blank=True)
    review_status = models.CharField(max_length=14, choices=Review.choices, default=Review.NONE, db_index=True)
    attempts = models.IntegerField(default=0)
    exact_duplicate_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    processing_started_at = models.DateTimeField(null=True, blank=True)
    processing_finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["owner", "-created_at"]), models.Index(fields=["owner", "sha256"])]


class SourceUnit(models.Model):
    """A page (PDF/image frame) or a sheet. Doubles as the durable processing checkpoint."""
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="units")
    kind = models.CharField(max_length=8)  # page | sheet
    index = models.IntegerField()  # 1-based page / sheet number
    label = models.CharField(max_length=200, blank=True)  # sheet name
    text = models.TextField(blank=True)
    method = models.CharField(max_length=12, blank=True)  # native | ocr | table
    confidence = models.FloatField(null=True, blank=True)
    warnings = models.JSONField(default=list)
    data = models.JSONField(null=True, blank=True)  # spreadsheet rows with cell refs
    ok = models.BooleanField(default=True)
    error = models.TextField(blank=True)
    search = SearchVectorField(null=True)

    class Meta:
        unique_together = [("document", "kind", "index")]
        ordering = ["index"]
        indexes = [GinIndex(fields=["search"], name="unit_search_gin")]


class JobAttempt(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="job_attempts")
    attempt_no = models.IntegerField()
    stage = models.CharField(max_length=30)
    status = models.CharField(max_length=12)  # started|ok|failed
    error = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]


class Record(models.Model):
    """One logical invoice. Columns hold the current (possibly corrected) values;
    `extracted` keeps the immutable original extraction."""
    class Review(models.TextChoices):
        NONE = "not_required"
        PENDING = "pending"
        RESOLVED = "resolved"

    id = models.BigAutoField(primary_key=True)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="records")
    ordinal = models.IntegerField(default=0)
    version = models.IntegerField(default=1)  # optimistic-lock counter, bumped on each correction
    invoice_number = models.CharField(max_length=100, null=True, blank=True)
    invoice_date = models.CharField(max_length=10, null=True, blank=True)  # ISO
    supplier_name = models.CharField(max_length=300, null=True, blank=True)
    customer_name = models.CharField(max_length=300, null=True, blank=True)
    subtotal = models.CharField(max_length=40, null=True, blank=True)  # decimal strings
    tax = models.CharField(max_length=40, null=True, blank=True)
    total = models.CharField(max_length=40, null=True, blank=True)
    currency = models.CharField(max_length=3, null=True, blank=True)
    original_values = models.JSONField(default=dict)  # raw strings as printed in the source
    extracted = models.JSONField(default=dict)  # immutable original model output (normalized)
    evidence = models.JSONField(default=dict)
    uncertain_fields = models.JSONField(default=list)
    source_pages = models.JSONField(default=list)
    boundary_uncertain = models.BooleanField(default=False)
    invoice_number_norm = models.CharField(max_length=100, blank=True, db_index=True)
    supplier_norm = models.CharField(max_length=300, blank=True, db_index=True)
    total_num = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    review_status = models.CharField(max_length=14, choices=Review.choices, default=Review.NONE, db_index=True)
    prompt_version = models.CharField(max_length=40, blank=True)
    model_name = models.CharField(max_length=100, blank=True)
    mode = models.CharField(max_length=20, default="llm")  # llm | fixture | deterministic
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["document_id", "ordinal"]
        unique_together = [("document", "ordinal")]
        indexes = [models.Index(fields=["document", "ordinal"]), models.Index(fields=["invoice_date"]),
                   models.Index(fields=["currency"])]


class LineItem(models.Model):
    record = models.ForeignKey(Record, on_delete=models.CASCADE, related_name="line_items")
    position = models.IntegerField()
    description = models.TextField(null=True, blank=True)
    quantity = models.CharField(max_length=40, null=True, blank=True)
    unit_price = models.CharField(max_length=40, null=True, blank=True)
    amount = models.CharField(max_length=40, null=True, blank=True)
    source_ref = models.CharField(max_length=100, blank=True)  # "p3" or "Sheet1!A5:D5"
    original = models.JSONField(default=dict)

    class Meta:
        ordering = ["position"]


class ValidationIssue(models.Model):
    class Severity(models.TextChoices):
        ERROR = "error"
        WARNING = "warning"
        INFO = "info"

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="issues")
    record = models.ForeignKey(Record, null=True, blank=True, on_delete=models.CASCADE, related_name="issues")
    rule_code = models.CharField(max_length=60, db_index=True)
    severity = models.CharField(max_length=8, choices=Severity.choices)
    field = models.CharField(max_length=60, blank=True)
    expected = models.CharField(max_length=200, blank=True)
    observed = models.CharField(max_length=200, blank=True)
    reason = models.TextField()
    source_refs = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class Correction(models.Model):
    record = models.ForeignKey(Record, on_delete=models.CASCADE, related_name="corrections")
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    field = models.CharField(max_length=60)
    old_value = models.TextField(null=True, blank=True)
    new_value = models.TextField(null=True, blank=True)
    record_version = models.IntegerField()  # version after this change
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class Comparison(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="comparisons")
    left = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="+")
    right = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=12)  # pdf_pdf | pdf_excel | other
    status = models.CharField(max_length=10, default="queued")  # queued|running|done|failed
    version = models.IntegerField(default=0)
    stale = models.BooleanField(default=False)
    summary = models.JSONField(default=dict)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    computed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class ComparisonMatch(models.Model):
    """Rows are versioned: older versions are kept so earlier discrepancies stay in history."""
    comparison = models.ForeignKey(Comparison, on_delete=models.CASCADE, related_name="matches")
    version = models.IntegerField()
    status = models.CharField(max_length=14)  # matched|mismatched|missing_left|missing_right|ambiguous|unverifiable
    left_record = models.ForeignKey(Record, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    right_record = models.ForeignKey(Record, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    differences = models.JSONField(default=list)
    candidates = models.JSONField(default=list)  # record ids for ambiguous pairings
    manual = models.BooleanField(default=False)
    left_snapshot = models.JSONField(default=dict)
    right_snapshot = models.JSONField(default=dict)

    class Meta:
        indexes = [models.Index(fields=["comparison", "version"])]


class ManualPairing(models.Model):
    """User-resolved pairings; survive recomputation. right_record null => explicitly 'no match'."""
    comparison = models.ForeignKey(Comparison, on_delete=models.CASCADE, related_name="pairings")
    left_record = models.ForeignKey(Record, on_delete=models.CASCADE, related_name="+")
    right_record = models.ForeignKey(Record, null=True, blank=True, on_delete=models.CASCADE, related_name="+")

    class Meta:
        unique_together = [("comparison", "left_record")]


class Chunk(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="chunks")
    record = models.ForeignKey(Record, null=True, blank=True, on_delete=models.CASCADE, related_name="chunks")
    ref = models.CharField(max_length=60, blank=True)  # p3 / Sheet1
    text = models.TextField()
    embedding = VectorField(dimensions=settings.EMBEDDING_DIM, null=True)
    is_current = models.BooleanField(default=True)

    class Meta:
        indexes = [
            HnswIndex(name="chunk_emb_hnsw", fields=["embedding"], m=16, ef_construction=64, opclasses=["vector_cosine_ops"]),
            models.Index(fields=["document", "is_current"]),
        ]
