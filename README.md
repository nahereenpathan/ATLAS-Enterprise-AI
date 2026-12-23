# ATLAS-Enterprise-AI


# ATLAS-Enterprise-AI

python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt 


# Project Overview

ATLAS Enterprise AI is a knowledge assistant that lets employees ask questions about approved company documents, such as leave policy, onboarding and IT security. It is designed to show the evidence behind each answer, and requests that involve an action need administrator approval. It also has Documents, Approvals and Metrics sections.  

 

## Architecture

```mermaid
flowchart TD
    UI["Web UI"] --> API["API layer<br/>main.py"]
    API --> MEM["Memory<br/>memory.py"]
    API --> RAG["RAG pipeline<br/>rag.py"]
    API --> APP["Approvals<br/>Admin check"]
    API --> OBS["Observability<br/>Metrics"]
    RAG --> VEC["Vector search<br/>vector.py"]
    RAG --> LLM["LLM<br/>Writes the answer"]
    VEC --> DB[("PostgreSQL<br/>Chunks and vectors")]
    DOC["Documents"] --> ING["Ingestion<br/>worker/ingest.py"]
    ING --> DB
```