import logging
import uuid
from pathlib import Path

from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    Request,
    UploadFile,
    File,
)
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.observability import initialize
from app.demo_context import principal, Principal
from app.config import get_settings
from app.db import connection, audit
from app.rag import chat
from app.guardrails import classify_input
from app.memory import history, save_turn, list_messages

from worker.ingest import process_file
from starlette.concurrency import run_in_threadpool

# ------------------------------------------------
# INITIALIZATION
# ------------------------------------------------

initialize()
log = logging.getLogger("atlas.api")

BASE = Path(__file__).resolve().parent

UPLOAD_DIR = BASE / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="Atlas Enterprise RAG",
    docs_url="/api/docs"
)

app.mount(
    "/static",
    StaticFiles(directory=BASE / "static"),
    name="static"
)

templates = Jinja2Templates(
    directory=BASE / "templates"
)


# ------------------------------------------------
# MODELS
# ------------------------------------------------

class Ask(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    conversation_id: uuid.UUID | None = None


class Feedback(BaseModel):
    document_id: str | None = None
    rating: int = Field(ge=-1, le=1)
    note: str = Field(default="", max_length=500)


class CompleteUpload(BaseModel):
    document_id: uuid.UUID


class ApprovalDecision(BaseModel):
    approve: bool


# ------------------------------------------------
# HOME
# ------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def home(request: Request):

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "region": "Google Gemini",
            "mode": "single-workspace demo"
        }
    )


# ------------------------------------------------
# HEALTH
# ------------------------------------------------

@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.get("/health/ready")
def ready():

    try:
        with connection() as conn:
            conn.execute("SELECT 1").fetchone()

        return {"status": "ready"}

    except Exception as exc:
        raise HTTPException(
            503,
            "Database unavailable"
        ) from exc


# ------------------------------------------------
# DOCUMENT UPLOAD - LOCAL STORAGE
# ------------------------------------------------


@app.post("/api/documents/uploads")
async def create_upload(
    file: UploadFile = File(...),
    p: Principal = Depends(principal)
):
    filename = Path(file.filename or "").name

    if not filename:
        raise HTTPException(400, "Filename required")

    suffix = Path(filename).suffix.lower()

    if suffix not in {".pdf", ".docx", ".txt", ".md"}:
        raise HTTPException(
            400,
            "Allowed types: PDF, DOCX, TXT, MD"
        )

    settings = get_settings()

    content = await file.read(settings.max_upload_bytes + 1)
    await file.close()

    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, "File too large")

    if not content:
        raise HTTPException(400, "Empty file")

    doc_id = str(uuid.uuid4())

    tenant_dir = UPLOAD_DIR / str(p.tenant)
    tenant_dir.mkdir(parents=True, exist_ok=True)

    file_path = (tenant_dir / f"{doc_id}{suffix}").resolve()

    try:
        file_path.write_bytes(content)

        # Save document record first
        with connection() as conn:
            conn.execute(
                """
                INSERT INTO documents
                (
                    id,
                    tenant_id,
                    title,
                    owner_sub,
                    allowed_groups,
                    s3_key,
                    status,
                    current_version
                )
                VALUES (%s,%s,%s,%s,%s,%s,'pending',1)
                """,
                (
                    doc_id,
                    p.tenant,
                    filename,
                    p.subject,
                    ["workspace"],
                    str(file_path)
                )
            )

            audit(
                conn,
                p.subject,
                p.tenant,
                "upload_requested",
                {"document_id": doc_id}
            )

        # Start ingestion immediately
        result = await run_in_threadpool(
            process_file,
            str(file_path)
        )

        return {
            "document_id": doc_id,
            "status": result["status"],
            "chunks": result["chunks"],
            "message": "Document indexed successfully"
        }

    except Exception as exc:
        log.exception("Upload or ingestion failed: %s", doc_id)

        with connection() as conn:
            conn.execute(
                """
                UPDATE documents
                SET status='failed'
                WHERE id=%s AND tenant_id=%s
                """,
                (doc_id, p.tenant)
            )

        raise HTTPException(
            502,
            "Document ingestion failed. Check backend logs."
        ) from exc



# ------------------------------------------------
# DOCUMENT INGESTION - GEMINI + PINECONE
# ------------------------------------------------

@app.post("/api/documents/complete")
def complete_upload(
    body: CompleteUpload,
    p: Principal = Depends(principal)
):

    with connection() as conn:

        row = conn.execute(
            """
            SELECT s3_key, status
            FROM documents
            WHERE id=%s AND tenant_id=%s
            """,
            (body.document_id, p.tenant)
        ).fetchone()

        if not row:
            raise HTTPException(404, "Document not found")

        if row["status"] == "ready":
            return {"status": "ready"}

        if row["status"] == "processing":
            raise HTTPException(409, "Already processing")

        file_path = Path(row["s3_key"])

        if not file_path.is_file():
            raise HTTPException(404, "Local file not found")

        

    try:

        process_file(str(file_path.resolve()),)

        with connection() as conn:

            conn.execute(
                """
                UPDATE documents
                SET status='ready'
                WHERE id=%s AND tenant_id=%s
                """,
                (body.document_id, p.tenant)
            )

        return {
            "status": "ready",
            "message": "Document processed successfully"
        }

    except Exception as exc:

        with connection() as conn:

            conn.execute(
                """
                UPDATE documents
                SET status='failed'
                WHERE id=%s AND tenant_id=%s
                """,
                (body.document_id, p.tenant)
            )

        raise HTTPException(
            502,
            "Document ingestion failed"
        ) from exc


# ------------------------------------------------
# LIST DOCUMENTS
# ------------------------------------------------

@app.get("/api/documents")
def documents(p: Principal = Depends(principal)):

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT
                id,
                title,
                status,
                current_version,
                created_at,
                allowed_groups
            FROM documents
            WHERE tenant_id=%s
            AND (
                allowed_groups && %s::text[]
                OR owner_sub=%s
            )
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (p.tenant, list(p.groups), p.subject)
        ).fetchall()

    return {"documents": rows}


# ------------------------------------------------
# CHAT - GEMINI THROUGH RAG
# ------------------------------------------------

@app.post("/api/chat")
def ask(
    body: Ask,
    p: Principal = Depends(principal)
):

    reason = classify_input(body.question)

    if reason:

        with connection() as conn:
            audit(
                conn,
                p.subject,
                p.tenant,
                "guardrail_input_blocked",
                {"reason": reason}
            )

        raise HTTPException(
            400,
            f"Input guardrail blocked this request ({reason})."
        )

    settings = get_settings()

    if settings.hitl_enabled and any(
        word in body.question.lower()
        for word in (
            "delete",
            "export",
            "send to",
            "update policy"
        )
    ):

        with connection() as conn:

            row = conn.execute(
                """
                INSERT INTO approvals
                (tenant_id, requester, question, status)
                VALUES (%s,%s,%s,%s)
                RETURNING id
                """,
                (p.tenant, p.subject, body.question, "pending")
            ).fetchone()

            audit(
                conn,
                p.subject,
                p.tenant,
                "approval_requested",
                {"id": str(row["id"])}
            )

        return {
            "answer": "This request requires administrator approval before any action.",
            "sources": [],
            "status": "pending"
        }

    conversation_id = body.conversation_id or uuid.uuid4()

    prior = history(p.tenant, conversation_id)

    result = chat(
        p,
        body.question,
        prior
    )

    save_turn(
        p.tenant,
        conversation_id,
        body.question,
        result["answer"]
    )

    if result.get("answer") == (
        "The response was blocked by the sensitive-data output guardrail."
    ):

        with connection() as conn:
            audit(
                conn,
                p.subject,
                p.tenant,
                "guardrail_output_blocked",
                {"conversation_id": str(conversation_id)}
            )

        result["status"] = "guardrail_blocked"
        result["sources"] = []

    return {
        **result,
        "conversation_id": str(conversation_id)
    }


# ------------------------------------------------
# CONVERSATION HISTORY
# ------------------------------------------------

@app.get("/api/conversations/{conversation_id}/messages")
def conversation_messages(
    conversation_id: uuid.UUID,
    p: Principal = Depends(principal)
):

    return {
        "conversation_id": str(conversation_id),
        "messages": list_messages(
            p.tenant,
            conversation_id
        )
    }


# ------------------------------------------------
# FEEDBACK
# ------------------------------------------------

@app.post("/api/feedback")
def feedback(
    body: Feedback,
    p: Principal = Depends(principal)
):

    with connection() as conn:

        conn.execute(
            """
            INSERT INTO feedback
            (tenant_id, actor, rating, note)
            VALUES (%s,%s,%s,%s)
            """,
            (p.tenant, p.subject, body.rating, body.note)
        )

    return {"saved": True}


# ------------------------------------------------
# ADMIN METRICS
# ------------------------------------------------

@app.get("/api/admin/metrics")
def metrics(p: Principal = Depends(principal)):

    with connection() as conn:

        docs = conn.execute(
            """
            SELECT status, count(*) AS total
            FROM documents
            WHERE tenant_id=%s
            GROUP BY status
            """,
            (p.tenant,)
        ).fetchall()

        fb = conn.execute(
            """
            SELECT rating, count(*) AS total
            FROM feedback
            WHERE tenant_id=%s
            GROUP BY rating
            """,
            (p.tenant,)
        ).fetchall()

    return {
        "documents": docs,
        "feedback": fb
    }


# ------------------------------------------------
# APPROVALS
# ------------------------------------------------

@app.get("/api/approvals")
def list_approvals(p: Principal = Depends(principal)):

    if not p.admin:
        raise HTTPException(403, "Admin only")

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT
                id,
                requester,
                question,
                status,
                reviewer,
                created_at,
                reviewed_at
            FROM approvals
            WHERE tenant_id=%s
            ORDER BY created_at DESC
            """,
            (p.tenant,)
        ).fetchall()

    return {"approvals": rows}


# ------------------------------------------------
# APPROVAL DECISION
# ------------------------------------------------

@app.post("/api/approvals/{approval_id}/decision")
def decide(
    approval_id: uuid.UUID,
    body: ApprovalDecision,
    p: Principal = Depends(principal)
):

    if not p.admin:
        raise HTTPException(403, "Admin only")

    with connection() as conn:

        row = conn.execute(
            """
            UPDATE approvals
            SET
                status=%s,
                reviewer=%s,
                reviewed_at=now()
            WHERE
                id=%s
                AND tenant_id=%s
                AND status='pending'
            RETURNING id
            """,
            (
                "approved" if body.approve else "rejected",
                p.subject,
                approval_id,
                p.tenant
            )
        ).fetchone()

        if not row:
            raise HTTPException(
                404,
                "Pending approval not found"
            )

        audit(
            conn,
            p.subject,
            p.tenant,
            "approval_decided",
            {
                "id": str(approval_id),
                "approved": body.approve
            }
        )

    return {
        "status": "approved" if body.approve else "rejected",
        "executed": False
    }


# ------------------------------------------------
# ADMIN GUARDRAILS
# ------------------------------------------------

@app.get("/api/admin/guardrails")
def guardrail_metrics(p: Principal = Depends(principal)):

    if not p.admin:
        raise HTTPException(403, "Admin only")

    with connection() as conn:

        rows = conn.execute(
            """
            SELECT action, count(*) AS total
            FROM audit_events
            WHERE tenant_id=%s
            AND action IN (
                'guardrail_input_blocked',
                'guardrail_output_blocked'
            )
            GROUP BY action
            ORDER BY action
            """,
            (p.tenant,)
        ).fetchall()

    return {
        "events": rows,
        "mode": "deterministic_demo",
        "managed_bedrock_guardrails": False
    }
