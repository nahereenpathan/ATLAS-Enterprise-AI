
import io
import logging
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app.gemini import embed
from app.vector import upsert
from app.config import get_settings
from app.db import connection, audit
from app.observability import trace, initialize


# ==========================================
# INITIALIZATION
# ==========================================

initialize()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("atlas.worker")


# ==========================================
# DOCUMENT PARSING
# ==========================================

def parse(blob: bytes, suffix: str):
    """Extract text from supported document formats."""

    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(blob))

        return [
            (i + 1, page.extract_text() or "")
            for i, page in enumerate(reader.pages)
        ]

    if suffix == ".docx":
        doc = Document(io.BytesIO(blob))

        text = "\n".join(
            paragraph.text for paragraph in doc.paragraphs
        )

        return [(1, text)]

    if suffix in (".txt", ".md"):
        return [(1, blob.decode("utf-8-sig"))]

    raise ValueError(
        f"Unsupported file format: {suffix}"
    )


# ==========================================
# TEXT CHUNKING
# ==========================================

def chunks(text, size=1200, overlap=180):
    """Split extracted text into overlapping chunks."""

    text = " ".join(text.split())

    if overlap >= size:
        raise ValueError("Chunk overlap must be smaller than chunk size")

    position = 0

    while position < len(text):

        chunk = text[position:position + size]

        if chunk.strip():
            yield chunk

        if position + size >= len(text):
            break

        position += size - overlap


# ==========================================
# DOCUMENT INGESTION
# GEMINI + PINECONE
# ==========================================

@trace("process_file")
def process_file(file_path: str):

    settings = get_settings()

    path = Path(file_path).resolve()

    log.info("Starting ingestion: %s", path)

    # --------------------------------------
    # STEP 1: Validate local file
    # --------------------------------------

    if not path.is_file():
        raise FileNotFoundError(
            f"Uploaded file not found: {path}"
        )

    suffix = path.suffix.lower()

    if suffix not in (".pdf", ".docx", ".txt", ".md"):
        raise ValueError("Unsupported file format")

    if path.stat().st_size > settings.max_upload_bytes:
        raise ValueError("Upload too large")

    # --------------------------------------
    # STEP 2: Find document in database
    # --------------------------------------

    with connection() as conn:

        doc = conn.execute(
            """
            SELECT *
            FROM documents
            WHERE s3_key = %s
            FOR UPDATE
            """,
            (str(path),)
        ).fetchone()

        if not doc:
            raise ValueError(
                f"Document record not found for path: {path}"
            )

        if doc["status"] == "ready":

            log.info(
                "Document already indexed: %s",
                doc["id"]
            )

            return {
                "document_id": str(doc["id"]),
                "status": "ready",
                "message": "Document already processed"
            }

        if doc["status"] not in (
            "pending",
            "failed",
            "processing"
        ):
            raise ValueError(
                f"Invalid document status: {doc['status']}"
            )

        conn.execute(
            """
            UPDATE documents
            SET status = 'processing'
            WHERE id = %s
            """,
            (doc["id"],)
        )

    # --------------------------------------
    # STEP 3: Extract text
    # --------------------------------------

    try:

        blob = path.read_bytes()

        if len(blob) > settings.max_upload_bytes:
            raise ValueError("Upload too large")

        if suffix == ".pdf":
            if not blob.startswith(b"%PDF"):
                raise ValueError("Invalid PDF file")

        pages = parse(blob, suffix)

        parts = [
            (page_number, chunk)
            for page_number, page_text in pages
            for chunk in chunks(page_text)
        ]

        if not parts:
            raise ValueError(
                "No extractable text found. "
                "Scanned PDFs require OCR."
            )

        log.info(
            "Extracted %d chunks from document %s",
            len(parts),
            doc["id"]
        )

        # ----------------------------------
        # STEP 4: Generate Gemini embeddings
        # ----------------------------------

        vectors = []

        allowed_groups = doc["allowed_groups"] or []

        for index, (page_number, part) in enumerate(parts):

            embedding = embed(part)

            if len(embedding) != settings.embed_dim:
                raise ValueError(
                    f"Embedding dimension mismatch: "
                    f"received {len(embedding)}, "
                    f"expected {settings.embed_dim}"
                )

            vector = {
                "id": (
                    f'{doc["id"]}:'
                    f'{doc["current_version"]}:'
                    f'{index}'
                ),

                "values": embedding,

                "metadata": {
                    "document_id": str(doc["id"]),
                    "title": doc["title"],
                    "page": page_number,
                    "text": part,
                    "owner_sub": doc["owner_sub"],
                    "allowed_groups": list(allowed_groups)
                }
            }

            vectors.append(vector)

        # ----------------------------------
        # STEP 5: Upsert vectors to Pinecone
        # ----------------------------------

        for index in range(0, len(vectors), 50):

            batch = vectors[index:index + 50]

            upsert(
                doc["tenant_id"],
                batch
            )

            log.info(
                "Pinecone batch uploaded: %d/%d",
                min(index + 50, len(vectors)),
                len(vectors)
            )

        # ----------------------------------
        # STEP 6: Mark document READY
        # ----------------------------------

        with connection() as conn:

            conn.execute(
                """
                UPDATE documents
                SET status = 'ready'
                WHERE id = %s
                """,
                (doc["id"],)
            )

            audit(
                conn,
                doc["owner_sub"],
                doc["tenant_id"],
                "ingest_ready",
                {
                    "document_id": str(doc["id"]),
                    "chunks": len(parts)
                }
            )

        log.info(
            "Document ingestion completed: %s",
            doc["id"]
        )

        return {
            "document_id": str(doc["id"]),
            "chunks": len(parts),
            "status": "ready"
        }

    # --------------------------------------
    # STEP 7: Handle ingestion errors
    # --------------------------------------

    except Exception:

        log.exception(
            "Document ingestion failed: %s",
            path
        )

        with connection() as conn:

            conn.execute(
                """
                UPDATE documents
                SET status = 'failed'
                WHERE id = %s
                """,
                (doc["id"],)
            )

        raise
