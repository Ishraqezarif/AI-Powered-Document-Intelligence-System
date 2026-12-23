"""Search indexing: full-text vectors for source units and embedded chunks (local fastembed model)."""
import logging
from functools import lru_cache

from django.conf import settings
from django.contrib.postgres.search import SearchVector
from django.db import connection, transaction

from .models import Chunk, Document, Record, SourceUnit

log = logging.getLogger(__name__)


class EmbeddingsUnavailable(Exception):
    pass


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding
    return TextEmbedding(model_name=settings.EMBEDDING_MODEL)


def embed(texts):
    if not settings.EMBEDDINGS_ENABLED:
        raise EmbeddingsUnavailable("Embeddings are disabled (EMBEDDINGS_ENABLED=0).")
    try:
        return [list(map(float, v)) for v in _model().embed(texts)]
    except Exception as e:
        raise EmbeddingsUnavailable(f"Embedding model unavailable: {type(e).__name__}: {e}")


def record_summary(r: Record) -> str:
    items = "; ".join(f"{(i.description or '')} x{i.quantity or '?'} @ {i.unit_price or '?'} = {i.amount or '?'}"
                      for i in r.line_items.all()[:40])
    return (f"Invoice {r.invoice_number or 'unknown'} from {r.supplier_name or 'unknown supplier'} to "
            f"{r.customer_name or 'unknown customer'} dated {r.invoice_date or 'unknown'}. Subtotal {r.subtotal or '?'}, "
            f"tax {r.tax or '?'}, total {r.total or '?'} {r.currency or ''}. Items: {items}")


def chunk_text(text, size=900, overlap=150):
    text = text.strip()
    if not text:
        return []
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i + size])
        i += size - overlap
    return out


@transaction.atomic
def index_document(doc: Document):
    """(Re)build full-text vectors and chunks for a document. Old chunks are dropped so obsolete versions never surface."""
    SourceUnit.objects.filter(document=doc).update(search=SearchVector("text", config="simple"))
    Chunk.objects.filter(document=doc).delete()
    chunks = []
    for r in doc.records.all():
        chunks.append(Chunk(document=doc, record=r, ref="record", text=record_summary(r)))
    for u in doc.units.all():
        for t in chunk_text(u.text):
            chunks.append(Chunk(document=doc, ref=f"{'p' if u.kind == 'page' else 'sheet:'}{u.index}", text=t))
    Chunk.objects.bulk_create(chunks, batch_size=500)
    return embed_pending(doc)


def embed_pending(doc: Document):
    """Embed chunks that lack vectors. Returns True if embeddings are in place, False if unavailable."""
    pending = list(Chunk.objects.filter(document=doc, embedding__isnull=True))
    try:
        for i in range(0, len(pending), 64):
            batch = pending[i:i + 64]
            vecs = embed([c.text for c in batch])
            for c, v in zip(batch, vecs):
                c.embedding = v
            Chunk.objects.bulk_update(batch, ["embedding"])
        return True
    except EmbeddingsUnavailable as e:
        log.warning("embeddings skipped for %s: %s", doc.pk, e)
        return False
