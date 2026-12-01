# bq-agent

Bug Database specialist **A2A agent** built on **ADK (Python)** with `agents-cli` and deployed to **GKE**. It answers *"Have we seen this software problem before, and how was it fixed?"* by running read-only semantic vector search over past engineering incidents in BigQuery (`code_assist_bugs.known_bugs`, region `us-central1`).

## Architecture & Capabilities

- **Framework:** Google ADK (`adk_python`) via `agents-cli`
- **Model:** Configured via `MODEL` environment variable (`gemini-3.5-flash` on `global`)
- **Tool (`find_similar_bugs(query: str) -> str`):**
  1. Embeds `query` with `text-embedding-004` (768-dim) in `us-central1`.
  2. Executes a read-only BigQuery `VECTOR_SEARCH` over `code_assist_bugs.known_bugs.description_embedding` (`distance_type => 'COSINE'`, `top_k => 3`), passing the query vector as a `FLOAT64` array query parameter and ordering by ascending cosine distance.
  3. Returns `bug_id`, `title`, `description`, `resolution`, and `cosine_distance` for each match, `"No similar bugs found."` when empty, or a graceful degradation message (without raising) on embedding/BigQuery errors.
- **A2A Interface:**
  - Single skill (`semantic_bug_search`) with example query: `"FastAPI returns a 500 on startup after a dependency bump."`
  - Agent card served at `/a2a/app/.well-known/agent-card.json` (and `/.well-known/agent-card.json`)
  - JSON-RPC endpoint at `/a2a/app` (supports A2A 1.0 and 0.3 compatibility)
- **GKE Runtime & Security:**
  - Public/external GKE LoadBalancer (`APP_URL=http://<EXTERNAL_IP>:8080`) advertised in the agent card
  - Workload Identity bound to GCP service account `bq-agent-app` with `roles/bigquery.jobUser`, `roles/bigquery.dataViewer`, and `roles/aiplatform.user` (no key files)

## Configuration

Copy `.env.example` to `.env`:

| Variable | Default / Example | Purpose |
| --- | --- | --- |
| `GOOGLE_GENAI_USE_ENTERPRISE` | `true` | Enable Vertex AI / Gemini platform backend |
| `GOOGLE_CLOUD_PROJECT` | `YOUR_PROJECT_ID` | GCP project ID |
| `GOOGLE_CLOUD_LOCATION` | `global` | Gemini model endpoint location |
| `MODEL` | `gemini-3.5-flash` | Gemini model ID |
| `BQ_DATASET` | `code_assist_bugs` | BigQuery dataset (read-only) |
| `BQ_TABLE` | `known_bugs` | BigQuery incident table (read-only) |
| `BQ_LOCATION` | `us-central1` | Region for BigQuery & `text-embedding-004` |
| `EMBEDDING_MODEL` | `text-embedding-004` | Embedding model matching stored vectors |

## Commands

```bash
# Install dependencies
agents-cli install

# Lint and type-check
agents-cli lint

# Run unit and integration tests
uv run pytest tests/unit tests/integration

# Run evaluation suite
agents-cli eval run

# Deploy to GKE Autopilot (Terraform + Cloud Build + Workload Identity + External LoadBalancer)
agents-cli deploy --project <YOUR_PROJECT_ID> --region us-central1 --no-confirm-project
```
