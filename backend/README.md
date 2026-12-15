# FeiDoc AI backend: stage 2

## Install and run

From PowerShell, run:

    cd backend
    python -m pip install -e ".[dev]"
    uvicorn app.main:app --reload

Configure QDRANT_HOST, QDRANT_HTTP_PORT, QDRANT_API_KEY,
QDRANT_COLLECTION, EMBEDDING_BASE_URL, EMBEDDING_API_KEY,
EMBEDDING_MODEL, LLM_BASE_URL, LLM_API_KEY, and LLM_MODEL in the
process environment. The Qdrant collection must contain a named dense vector
and chunk payload fields content, document_title, and allowed_depts.

The chat route is POST /api/chat/stream and accepts a JSON question field.
It returns Server-Sent Events with token, done, and (on backend failure)
error events. The authentication middleware must set request.state.user to
an object or mapping containing the user ID and current department IDs, or
create_app(auth_resolver=...) must be supplied. That resolver is the
integration point for validating a session/JWT and loading memberships from
the authoritative user-department store. The endpoint never accepts department
IDs from the request body and rejects requests without a trusted identity.

## Retrieval and access control

The dense Qdrant query and the BM25 corpus scroll both receive the same
allowed_depts MatchAny filter. An empty membership list returns no results
without making a Qdrant request. The BM25 corpus scan is capped at 10,000
authorized chunks per query; deployments with larger corpora should replace it
with a permission-filtered lexical index. RRF fuses the two ranked lists, and
the optional reranker can implement the Reranker.rerank(query, chunks)
interface. The final candidate set remains restricted to authorized Qdrant
results even if a reranker returns additional items.

## Tests

Run python -m pytest -q from the backend directory.
