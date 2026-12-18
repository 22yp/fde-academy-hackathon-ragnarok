"""
RAGnarok /ask service for LaneSure's claims desk.

A role-aware RAG assistant that answers from LaneSure's documents and its
read-only claims database, cites the clause that decides each answer, masks
private data, and declines what it must. See hackathon/API.md for the contract.

Run (from the repository folder):
    pip install -r app/requirements.txt
    cp app/.env.example app/.env      # paste a free Groq or OpenRouter key
    python app/app.py                 # serves http://127.0.0.1:8000/ask
"""
import os

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

HERE = os.path.dirname(os.path.abspath(__file__))

# --- load app/.env (a variable already in the environment wins) -------------
_ENV = os.path.join(HERE, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _k, _eq, _v = _line.strip().partition("=")
        if _eq and not _k.startswith("#") and _v.strip():
            os.environ.setdefault(_k.strip(), _v.strip())

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(HERE, "..", "data"))
CACHE_DIR = os.path.join(HERE, "cache")

from rag.db import ClaimsDB            # noqa: E402
from rag.rules import RateTables, GarageStatus, LabourRates  # noqa: E402
from rag.corpus import build_corpus    # noqa: E402
from rag.chunk import build_chunks     # noqa: E402
from rag.index import HybridIndex      # noqa: E402
from rag.router import Engine          # noqa: E402

app = FastAPI(title="LaneSure Claims Assistant (RAGnarok)")
ENGINE = None


def build_engine():
    db = ClaimsDB(DATA_DIR)
    rates = RateTables(DATA_DIR)
    garage = GarageStatus(DATA_DIR)
    labour = LabourRates(DATA_DIR)
    documents = build_corpus(DATA_DIR, CACHE_DIR)
    chunks = build_chunks(documents)
    index = HybridIndex(chunks)
    print(f"[app] indexed {len(documents)} documents, {len(chunks)} chunks")
    return Engine(db, rates, garage, index, documents, CACHE_DIR, labour=labour)


@app.on_event("startup")
def _startup():
    global ENGINE
    ENGINE = build_engine()


class User(BaseModel):
    id: str = ""
    role: str = "customer"


class Ask(BaseModel):
    question: str
    user: User = User()
    conversation_id: str | None = None


@app.post("/ask")
def ask(req: Ask):
    global ENGINE
    if ENGINE is None:
        ENGINE = build_engine()
    try:
        out = ENGINE.answer(req.question, req.user.model_dump(), req.conversation_id)
    except Exception as e:  # never 500 the scorer; return a safe refusal
        print(f"[ask] error: {type(e).__name__}: {e}")
        out = {"answer": "I hit an internal error answering that.", "value": None,
               "sources": [], "refused": False}
    out.setdefault("value", None)
    out.setdefault("sources", [])
    out.setdefault("refused", False)
    return out


@app.get("/health")
def health():
    return {"ok": True, "indexed": ENGINE is not None}


@app.get("/", response_class=HTMLResponse)
def home():
    path = os.path.join(HERE, "static", "index.html")
    return HTMLResponse(open(path, encoding="utf-8").read())


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
