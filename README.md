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



# Architecture 

                User (Web UI)
                     |
              API (app/main.py)
          /          |            \
   Chat + Memory   Approvals    Observability
    (memory.py)   (admin check)  (metrics)
         |
    RAG (rag.py) ----> LLM
         |
  Vector search (vector.py)
         |
  Database / vector index
         ^
         |
  Ingestion (worker/ingest.py) <---- Documents