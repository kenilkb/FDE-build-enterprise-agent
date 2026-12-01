# Technical Architecture & Design Deep Dive

This document explains the architectural decisions, protocol mechanics, state-propagation patterns, security boundaries, and long-term memory design of the **Enterprise Multi-Agent Code Assist** platform.

![Code Assist — Heterogeneous Enterprise Multi-Agent System Architecture](images/01-system-architecture.png)

---

## 1. Architectural Principles

1. **Right Runtime & Framework per Workload (Heterogeneous Polyglot Fleet)**
   - **Vertex AI Agent Runtime** hosts managed ADK orchestrators and IAM-gated internal specialists (`code-assistant`, `github-agent`) with zero infrastructure management and native Gemini Enterprise integration.
   - **Cloud Run** hosts auto-scaling HTTP A2A containers (`stackexchange-agent` built on **LangGraph**, and `salesforce-agent` built on **ADK**).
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
- A `RemoteA2aAgent` is a `BaseAgent` (not an `LlmAgent`), so it has **no `output_key` parameter**, and a workflow node's output is captured only from `event.output` (which a `RemoteA2aAgent` does not populate).
- **`code-assistant/app/callbacks.py` (`capture_response_to_state(state_key)`)** solves this cleanly via an `after_agent_callback`: when a remote A2A branch finishes, it scans `reversed(callback_context.session.events)` for the latest text event authored by `callback_context.agent_name` and writes it to `callback_context.state[state_key]` (persisted as a tracked `state_delta`), enabling `code_assist_synthesizer` to interpolate `{bug_findings?}`, `{salesforce_findings?}`, `{github_findings?}`, and `{stackexchange_findings?}` (where `?` makes missing keys optional instead of raising `KeyError`).

### 2.2 Why a `JoinNode` Synchronization Barrier Is Required
The five specialist branches run concurrently and complete at different latencies. A `JoinNode` (`merge = JoinNode(name="merge")`) blocks until **all 5 incoming branches** finish before triggering `code_assist_synthesizer`. Without `JoinNode`, a regular fan-in target would execute repeatedly (once per branch arrival) with incomplete findings.

### 2.3 Why `CleanQueryRemoteA2aAgent` Exists for Deterministic Sub-Agents
By default, `RemoteA2aAgent._construct_message_parts_from_session()` serializes the **entire upstream session history** into the outgoing A2A message, including wrapper text such as:
```text
For context: [query_extractor] said: FastAPI PydanticUserError startup 500
```
LLM-backed specialists (`github_agent`, `salesforce_agent`, `bug_db_agent`) ignore conversational framing naturally. However, `stackexchange_agent` is a **deterministic, zero-LLM LangGraph node** that sends the raw message straight to the Stack Exchange search API — searching the literal `"For context: [query_extractor] said: ..."` string yields zero hits.

`CleanQueryRemoteA2aAgent` (`code-assistant/app/app_utils/clean_query_a2a.py`) overrides `_construct_message_parts_from_session(ctx)` to send a single `Part(text=ctx.session.state["clean_query"])` whenever `clean_query` is present, falling back to standard session serialization otherwise.

---

## 3. A2A Protocol Interoperability (`a2a-sdk` `0.3.x` ↔ `1.x`) & Cross-Runtime Auth

![A2A Protocol Interoperability & Cross-Runtime Authentication](images/02-a2a-auth-runtimes.png)

### 3.1 Protocol Version Skew (`a2a-sdk` `0.3.x` vs `1.x`)
- `google-adk` pins `a2a-sdk<0.4` (`0.3.x` client).
- `stackexchange-agent` is built independently on LangGraph + **`a2a-sdk` `1.x`**.
- In `a2a-sdk` `1.x`, `AgentCard` moved the endpoint URL into `supported_interfaces` and dropped legacy top-level `url` and `preferredTransport`, causing a `0.3.x` client to fail with `ValidationError: url Field required`.
- **Resolution**: In `stackexchange-agent/app/server.py`, `build_agent_card()` advertises **both** `protocol_version="1.0"` and `protocol_version="0.3"` `AgentInterface` entries on `/a2a/jsonrpc` (which makes `a2a-sdk` 1.x emit legacy top-level `url`/`preferredTransport`), and `create_jsonrpc_routes(..., enable_v0_3_compat=True)` accepts legacy `0.3` JSON-RPC payloads.

### 3.2 Authentication & Authorization Across Runtimes
- **`GoogleADCAuth` (`code-assistant/app/auth.py`)**: Subclasses `httpx.Auth` and calls `self._creds.before_request(self._req, request.method, str(request.url), request.headers)` on every request so Google OAuth2 access tokens refresh automatically locally (user ADC) and on Agent Runtime (`service-<PROJECT_NUMBER>@gcp-sa-aiplatform-re.iam.gserviceaccount.com`).
- **401 vs. 403**: A missing token returns **`401 UNAUTHENTICATED`**; a valid token without IAM authorization returns **`403 PERMISSION_DENIED`** (resolved by granting `roles/aiplatform.user` and `roles/discoveryengine.viewer` to the Agent Runtime service agent).
- **Production Fleet Governance (`Agent Gateway`)**: While this reference implementation uses runtime service accounts + ADC tokens, enterprise production fleets can enable Agent Identity mode with **Agent Gateway** (SPIFFE X.509 mTLS + DPoP proof + IAM allow/deny policies using `roles/iap.egressor` and CEL conditions).
- **Salesforce 2-Legged OAuth (`salesforce-agent/app/salesforce_client.py` & `app/tools.py`)**: Uses `grant_type=client_credentials` bound to an External Client App's Run-As user (no interactive consent), caches the session token for `SALESFORCE_TOKEN_TTL_SECONDS - 60s` (since Salesforce omits `expires_in`), and automatically re-authenticates once on HTTP `401`.

---

## 4. On-Demand Skill Discovery + Developer Knowledge MCP

`manual_search_agent` combines two grounding tools:
1. **Internal Engineering Handbook (`VertexAiSearchTool`)**: Queries `code-manuals-datastore` (`bypass_multi_tools_limit=True` permits co-locating `VertexAiSearchTool` with function/MCP tools).
2. **Official Google Developer Docs (`SkillToolset` + `McpToolset`)**: Connects to `https://developerknowledge.googleapis.com/mcp` (`search_documents`, `get_documents`, `answer_query`) authenticated with ADC OAuth2 + `X-Goog-User-Project`. Instead of hardcoding verbose tool-use instructions into the base prompt, `manual_search_agent` dynamically discovers and loads `using-developer-knowledge-mcp` from `GCPSkillRegistry` (`us-central1`).
   - **Create-Only Design (`scripts/publish_skill.py`)**: Updating an existing skill does not refresh the registry's semantic search index; to change a skill, delete and recreate it (deleted skill IDs are reserved for 24h).

---

## 5. Per-User Long-Term Memory Over A2A (`Vertex AI Memory Bank`)

![Per-User Long-Term Memory Across Stateless A2A Conversations](images/03-memory-bank-flow.png)

### How Per-User Recall Works Across Separate Conversations
1. **Caller (`code-assistant/app/app_utils/a2a.py`)**: `user_id_meta_provider(ctx, a2a_message)` returns `{"user_id": ctx.user_id}`, attached to `RemoteA2aAgent(..., a2a_request_meta_provider=user_id_meta_provider)`.
2. **Receiver (`salesforce-agent/app/app_utils/a2a.py`)**: `_user_scoped_request_converter` converts the A2A request via `convert_a2a_request_to_agent_run_request` and overrides `run_request.user_id` with `(request.metadata or {}).get("user_id")`, preventing fallback to the per-conversation `A2A_USER_{context_id}` default while keeping `session_id` per-conversation.
3. **Read & Write (`salesforce-agent/app/agent.py` & `app/app_utils/services.py`)**:
   - **Service Selection**: When `MEMORY_BANK_ID` is set (the numeric Agent Engine ID, e.g., `1234567890`), `get_memory_service()` builds `VertexAiMemoryBankService(project=..., location=MEMORY_BANK_LOCATION, agent_engine_id=MEMORY_BANK_ID)`; otherwise it falls back to `InMemoryMemoryService`.
   - **Read Path**: `PreloadMemoryTool()` injects stored durable user facts for `{app_name="app", user_id}` before each turn.
   - **Write Path**: `after_agent_callback=generate_memories_callback` calls `await callback_context.add_session_to_memory()` asynchronously on the **full session** (preserving the user's initial prompt across multi-step tool calls). Memory Bank selectively extracts durable user facts (team, role, tech preferences) rather than transient troubleshooting queries, and automatically deduplicates repeated statements.
