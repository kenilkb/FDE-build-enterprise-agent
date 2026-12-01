# Technical Architecture & Design Deep Dive

This document explains the architectural decisions, protocol mechanics, state-propagation patterns, security boundaries, and long-term memory design of the **Enterprise Multi-Agent Code Assist** platform.

---

## 1. Architectural Principles

1. **Right Runtime & Framework per Workload (Heterogeneous Polyglot Fleet)**
   - **Vertex AI Agent Runtime** hosts managed ADK orchestrators and IAM-gated internal specialists (`code-assistant`, `github-agent`) with zero infrastructure management and native Gemini Enterprise integration.
   - **Cloud Run** hosts stateless/auto-scaling HTTP A2A containers (`stackexchange-agent` built on **LangGraph**, and `salesforce-agent` built on **ADK**).
   - **GKE Autopilot** hosts Kubernetes-native workloads (`bq-agent`) provisioned via Terraform with private nodes, Cloud NAT, HorizontalPodAutoscaler (`2–10` replicas), PodDisruptionBudget, and **Workload Identity**.
2. **Deterministic Graph Orchestration over Open-Ended Routing**
   - Rather than relying on an LLM router to serially guess which specialist to call, `code-assistant` uses an **ADK 2.0 `Workflow` graph** (`START -> query_extractor -> 5-way parallel fan-out -> JoinNode -> synthesizer`). Every incident is checked against internal bugs, runbooks, official docs, ADRs, GitHub issues, and Stack Exchange **simultaneously** in a single parallel wave.
3. **Strict Source Hierarchy in Synthesis**
   - `code_assist_synthesizer` enforces explicit epistemic precedence: **Internal Incident/Policy Sources** (*BigQuery Bug DB, Engineering Handbook, Salesforce ADRs*) and **Official Google Developer Docs** take precedence over **Community Sources** (*GitHub, Stack Exchange*) whenever recommendations conflict, and every claim must cite its origin.
4. **Endpoint Split: Global Models vs. Regional State/Embeddings**
   - Gemini `gemini-3.5-flash` is served from `GOOGLE_CLOUD_LOCATION=global`.
   - Stateful and co-located services MUST target regional endpoints (`us-central1`):
     - **Vertex AI Memory Bank** (`MEMORY_BANK_LOCATION=us-central1` — the `global` endpoint does not serve the `memories` subresource and returns `404`).
     - **GCP Skill Registry** (`SKILL_REGISTRY_LOCATION=us-central1`).
     - **BigQuery `VECTOR_SEARCH` + `text-embedding-004`** (`BQ_LOCATION=us-central1`).

---

## 2. Root Orchestrator Mechanics (`code-assistant`)

### 2.1 Why `capture_response_to_state` Is Needed for `RemoteA2aAgent`
In ADK 2.0 `Workflow` graphs:
- An in-process `LlmAgent` (such as `query_extractor` and `manual_search_agent`) supports `output_key="..."`, which automatically writes its final response into `session.state[output_key]`.
- A `RemoteA2aAgent` is a `BaseAgent` (not an `LlmAgent`), so it has **no `output_key` parameter**, and `JoinNode` outputs a predecessor map only to its immediate `node_input` rather than templated prompt variables.
- **`app/callbacks.py` (`capture_response_to_state(state_key)`)** solves this cleanly via an `after_agent_callback`: when a remote A2A branch finishes, it scans `reversed(callback_context.session.events)` for the latest text event authored by `callback_context.agent_name` and writes it to `callback_context.state[state_key]` (persisted as a tracked `state_delta`), enabling `code_assist_synthesizer` to interpolate `{bug_findings?}`, `{salesforce_findings?}`, `{github_findings?}`, and `{stackexchange_findings?}` (where the `?` suffix makes missing keys optional instead of raising `KeyError`).

### 2.2 Why `CleanQueryRemoteA2aAgent` Exists for Deterministic Sub-Agents
By default, `RemoteA2aAgent._construct_message_parts_from_session()` serializes the **entire upstream session history** into the outgoing A2A message, including wrapper text such as:
```text
For context: [query_extractor] said: FastAPI PydanticUserError startup 500
```
LLM-backed specialists (`github_agent`, `salesforce_agent`, `bug_db_agent`) handle conversational context naturally. However, `stackexchange_agent` is a **deterministic, zero-LLM LangGraph node** that passes the raw user message straight to the Stack Exchange search API — searching the literal `"For context: [query_extractor] said: ..."` string yields zero hits.

`CleanQueryRemoteA2aAgent` (`code-assistant/app/app_utils/clean_query_a2a.py`) overrides `_construct_message_parts_from_session(ctx)` to send a single `Part(text=ctx.session.state["clean_query"])` whenever `clean_query` is present, falling back to standard session serialization otherwise.

---

## 3. A2A Protocol Interoperability (`a2a-sdk` `0.3.x` ↔ `1.x`)

A critical real-world enterprise challenge is **protocol version skew** across independently deployed agents:
- `google-adk` pins `a2a-sdk<0.4` (`0.3.x` client).
- `stackexchange-agent` is built independently on LangGraph + **`a2a-sdk` `1.x`**.

In `a2a-sdk` `1.x`, `AgentCard` moved the endpoint URL into `supported_interfaces` and dropped the legacy top-level `url` and `preferredTransport` fields by default, causing a `0.3.x` client to fail card parsing with `ValidationError: url Field required`.

**How interoperability is achieved across the fleet:**
1. **ADK-to-ADK Specialists (`github_agent`, `salesforce_agent`, `bug_db_agent`)**:
   - Configured on the root with `use_legacy=False` to activate ADK's modern A2A executor extension (`https://google.github.io/adk-docs/a2a/a2a-extension/`).
2. **ADK-to-LangGraph Specialist (`stackexchange_agent`)**:
   - In `stackexchange-agent/app/server.py`, `build_agent_card()` advertises **both** `protocol_version="1.0"` and `protocol_version="0.3"` `AgentInterface` entries on `/a2a/jsonrpc`, which causes `a2a-sdk` `1.x` serialization to emit the legacy top-level `url` and `preferredTransport` fields alongside `supportedInterfaces`.
   - `create_jsonrpc_routes(..., enable_v0_3_compat=True)` accepts legacy `0.3` JSON-RPC `message/send` payloads seamlessly.
   - Configured on the root using the standard client (`CleanQueryRemoteA2aAgent` without `use_legacy=False`).

---

## 4. On-Demand Skill Discovery + Developer Knowledge MCP

`manual_search_agent` combines two grounding mechanisms:
1. **Internal Engineering Handbook (`VertexAiSearchTool`)**:
   - Queries `projects/{PROJECT_ID}/locations/global/collections/default_collection/dataStores/code-manuals-datastore` (`bypass_multi_tools_limit=True` allows mixing `VertexAiSearchTool` with function/MCP tools in the same agent).
2. **Official Google Docs (`SkillToolset` + `McpToolset`)**:
   - Connects to `https://developerknowledge.googleapis.com/mcp` (`search_documents`, `get_documents`, `answer_query`) authenticated with ADC OAuth2 + `X-Goog-User-Project`.
   - Rather than bloating the base system prompt with MCP tool pagination/deduplication rules, `manual_search_agent` uses `GCPSkillRegistry` (`us-central1`) to discover and load `using-developer-knowledge-mcp` on demand when an incident involves a Google Cloud / Firebase / Android / Go / ADK product.
   - **Design Note (`scripts/publish_skill.py`)**: Publishing is intentionally **create-only** because updating an existing skill in the registry does not re-index its semantic search embeddings; to modify a skill, delete and recreate it (noting the 24-hour skill ID reservation window).

---

## 5. Cross-Service Security & Authentication Architecture

```mermaid
flowchart LR
    subgraph Inbound["User Plane"]
        GE["Gemini Enterprise"]
    end

    subgraph Orchestrator["Agent Runtime (us-central1)"]
        CA["code-assistant<br/>SA: service-PROJECT_NUM@gcp-sa-aiplatform-re"]
        GH["github-agent<br/>IAM-Protected ReasoningEngine"]
    end

    subgraph CloudRun["Cloud Run (us-central1)"]
        SE["stackexchange-agent<br/>Public (--allow-unauthenticated)"]
        SF["salesforce-agent<br/>roles/run.invoker: allUsers"]
    end

    subgraph GKE["GKE Autopilot (us-central1)"]
        BQ["bq-agent Pod<br/>KSA: bq-agent/bq-agent<br/>Workload Identity -> GSA: bq-agent-app"]
    end

    GE -->|"Google Identity + user_id"| CA
    CA -->|"GoogleADCAuth Bearer Token<br/>(roles/aiplatform.user)"| GH
    CA -->|"HTTPS (No Auth)"| SE
    CA -->|"HTTPS + metadata.user_id"| SF
    CA -->|"HTTP :8080 (No Auth)"| BQ

    GH -->|"Authorization: Bearer GITHUB_PAT"| GHMCP["GitHub Copilot MCP"]
    SF -->|"2LO OAuth2 client_credentials<br/>POST /services/oauth2/token"| SFAPI["Salesforce REST/SOSL API"]
    SF -->|"Cloud Run Default SA ADC"| VMB["Vertex AI Memory Bank"]
    BQ -->|"Workload Identity ADC<br/>(bigquery.jobUser + dataViewer + aiplatform.user)"| BQAPI["BigQuery + Vertex Embeddings"]
```

### Key Auth Details
- **`GoogleADCAuth` (`code-assistant/app/auth.py`)**: Subclasses `httpx.Auth` and invokes `self._creds.before_request(self._req, request.method, str(request.url), request.headers)` on every request so expired OAuth2 access tokens are refreshed automatically by `google-auth` both locally (`gcloud auth application-default login`) and on Agent Runtime (`service-<PROJECT_NUMBER>@gcp-sa-aiplatform-re.iam.gserviceaccount.com`).
- **Agent Runtime Passthrough URL vs. Engine URL**:
  - Agent Card URL uses `/reasoningEngines/v1/.../api/a2a/app/.well-known/agent-card.json` (HTTP passthrough into the container).
  - Native ADK CLI queries use `/v1/projects/<PROJECT_NUMBER>/locations/us-central1/reasoningEngines/<ENGINE_ID>`.
- **Salesforce 2-Legged OAuth (`salesforce-agent/app/salesforce_client.py` & `app/tools.py`)**:
  - Uses `grant_type=client_credentials` (app-only identity bound to a Salesforce Run-As user with *Query All Files*, requiring zero interactive end-user OAuth consent).
  - Because Salesforce omits `expires_in` on client-credentials tokens, `tools.py` caches `{access_token, instance_url, expires_at}` in session state for `SALESFORCE_TOKEN_TTL_SECONDS - 60s` and transparently re-authenticates once on HTTP `401`.

---

## 6. Per-User Long-Term Memory Over A2A (`Vertex AI Memory Bank`)

### The Problem
Every A2A request from `code-assistant` to `salesforce-agent` creates a fresh conversation context (`context_id`). By default, ADK's A2A server maps unauthenticated callers to a synthetic per-conversation user ID (`A2A_USER_{context_id}`). Without propagating the real end-user ID:
1. Session 1 stores memories under `A2A_USER_ctx-111`.
2. Session 2 searches memories under `A2A_USER_ctx-222` and recalls **nothing**.

### The End-to-End Solution
1. **Caller Side (`code-assistant/app/app_utils/a2a.py`)**:
   - `user_id_meta_provider(ctx, a2a_message)` returns `{"user_id": ctx.user_id}`.
   - Wired onto `RemoteA2aAgent(..., a2a_request_meta_provider=user_id_meta_provider)`.
2. **Receiver Side (`salesforce-agent/app/app_utils/a2a.py`)**:
   - `_user_scoped_request_converter` converts the incoming A2A request via `convert_a2a_request_to_agent_run_request`, extracts `(request.metadata or {}).get("user_id")`, and overrides `run_request.user_id` while keeping `run_request.session_id` per-conversation.
3. **Memory Read & Write (`salesforce-agent/app/agent.py` & `app/app_utils/services.py`)**:
   - **Service Selection**: When `MEMORY_BANK_ID` is set (the numeric Agent Engine ID, e.g., `1234567890`), `get_memory_service()` instantiates `VertexAiMemoryBankService(project=..., location=MEMORY_BANK_LOCATION, agent_engine_id=MEMORY_BANK_ID)`; otherwise it falls back to `InMemoryMemoryService` for offline unit tests and local dev.
   - **Read Path**: `PreloadMemoryTool()` runs before each turn and injects recalled user facts for `{app_name="app", user_id}` into the model context.
   - **Write Path**: `after_agent_callback=generate_memories_callback` calls `await callback_context.add_session_to_memory()`. Passing the **full session** (rather than only trailing events) ensures the user's initial prompt remains in scope even after multi-step tool calls (`search_salesforce`).
