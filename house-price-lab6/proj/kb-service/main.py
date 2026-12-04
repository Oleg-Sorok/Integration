import hashlib
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field
from psycopg.rows import dict_row
from prometheus_client import Counter, Histogram, generate_latest
from sentence_transformers import SentenceTransformer

EMBEDDINGS_MODEL = os.getenv("EMBEDDINGS_MODEL", "BAAI/bge-small-en-v1.5")
EMBEDDING_DIMENSION = 384
CORPUS_PATH = Path("/app/corpus.json")

SEARCH_REQUESTS = Counter(
    "rag_search_total", "Knowledge-base vector search requests", ["status"]
)
SEARCH_LATENCY = Histogram(
    "rag_search_seconds", "Knowledge-base vector search latency"
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kb-api")


def connect():
    password = Path("/run/secrets/db_password").read_text(encoding="utf-8").strip()
    if not password:
        raise RuntimeError("Docker secret db_password is empty")
    return psycopg.connect(
        host="postgres",
        dbname=os.getenv("POSTGRES_DB", "orders"),
        user=os.getenv("POSTGRES_USER", "orders"),
        password=password,
        row_factory=dict_row,
    )


def to_pgvector(values) -> str:
    if len(values) != EMBEDDING_DIMENSION:
        raise ValueError(
            f"Expected {EMBEDDING_DIMENSION}-dimensional embedding, got {len(values)}"
        )
    return "[" + ",".join(str(float(value)) for value in values) + "]"


def initialise_index(model: SentenceTransformer) -> int:
    documents = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    if not documents:
        raise RuntimeError("The knowledge corpus is empty")

    fingerprint = hashlib.sha256(
        json.dumps(
            [EMBEDDINGS_MODEL, documents],
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()

    with connect() as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS vector")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS passages (
                id BIGSERIAL PRIMARY KEY,
                source TEXT NOT NULL,
                section TEXT NOT NULL,
                page INTEGER,
                content TEXT NOT NULL,
                embedding vector(384) NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS rag_index_meta (
                id INTEGER PRIMARY KEY,
                fingerprint TEXT NOT NULL
            )
            """
        )

        current = db.execute(
            "SELECT fingerprint FROM rag_index_meta WHERE id = 1"
        ).fetchone()
        count = db.execute("SELECT count(*) AS total FROM passages").fetchone()["total"]

        if (
            current is None
            or current["fingerprint"] != fingerprint
            or count != len(documents)
        ):
            vectors = model.encode(
                [item["content"] for item in documents],
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            db.execute("TRUNCATE TABLE passages RESTART IDENTITY")
            for document, vector in zip(documents, vectors):
                db.execute(
                    """
                    INSERT INTO passages(source, section, page, content, embedding)
                    VALUES (%s, %s, %s, %s, %s::vector)
                    """,
                    (
                        document["source"],
                        document["section"],
                        document.get("page"),
                        document["content"],
                        to_pgvector(vector),
                    ),
                )
            db.execute(
                """
                INSERT INTO rag_index_meta(id, fingerprint)
                VALUES (1, %s)
                ON CONFLICT (id) DO UPDATE
                SET fingerprint = EXCLUDED.fingerprint
                """,
                (fingerprint,),
            )
            logger.info("Indexed %s knowledge passages", len(documents))

        db.execute(
            """
            CREATE INDEX IF NOT EXISTS passages_embedding_hnsw
            ON passages USING hnsw (embedding vector_cosine_ops)
            """
        )
        return db.execute("SELECT count(*) AS total FROM passages").fetchone()["total"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Loading embedding model %s on CPU", EMBEDDINGS_MODEL)
    model = SentenceTransformer(EMBEDDINGS_MODEL, device="cpu")
    dimension = model.get_sentence_embedding_dimension()
    if dimension != EMBEDDING_DIMENSION:
        raise RuntimeError(
            f"Embedding model dimension is {dimension}; expected {EMBEDDING_DIMENSION}"
        )
    passage_count = initialise_index(model)
    app.state.embedding_model = model
    app.state.passage_count = passage_count
    logger.info(
        "Knowledge base ready: passages=%s model=%s dimension=%s",
        passage_count,
        EMBEDDINGS_MODEL,
        dimension,
    )
    yield


app = FastAPI(title="Knowledge Base API — Lab 6 Basic RAG", lifespan=lifespan)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    k: int = Field(default=5, ge=1, le=20)


@app.get("/health")
def health():
    with connect() as db:
        count = db.execute("SELECT count(*) AS total FROM passages").fetchone()["total"]
    return {
        "status": "ok",
        "passages": count,
        "embedding_model": EMBEDDINGS_MODEL,
        "dimension": EMBEDDING_DIMENSION,
        "retrieval": "vector",
    }


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type="text/plain; version=0.0.4")


@app.post("/search")
def search(request: SearchRequest):
    try:
        with SEARCH_LATENCY.time():
            query_embedding = app.state.embedding_model.encode(
                "Represent this sentence for searching relevant passages: "
                + request.query,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            vector = to_pgvector(query_embedding)
            with connect() as db:
                rows = db.execute(
                    """
                    SELECT
                        id,
                        source,
                        section,
                        page,
                        content,
                        1 - (embedding <=> %s::vector) AS similarity
                    FROM passages
                    ORDER BY embedding <=> %s::vector
                    LIMIT %s
                    """,
                    (vector, vector, request.k),
                ).fetchall()
        SEARCH_REQUESTS.labels(status="ok").inc()
        return {
            "query": request.query,
            "retrieval": "vector",
            "count": len(rows),
            "passages": rows,
        }
    except Exception as exc:
        SEARCH_REQUESTS.labels(status="error").inc()
        logger.exception("Vector search failed")
        raise HTTPException(status_code=500, detail="Vector search failed") from exc
