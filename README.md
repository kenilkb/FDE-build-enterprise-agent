# Enterprise Multi-Agent Code Assist Platform (`FDE-build-enterprise-agent`)

An end-to-end **Heterogeneous Enterprise Multi-Agent System** (*Code Assist*) that researches production software errors for engineering teams. Built across multiple frameworks (**Google ADK 2.0** and **LangGraph**) and three Google Cloud compute runtimes (**Vertex AI Agent Runtime**, **Cloud Run**, and **GKE Autopilot**), all cooperating as one unified system over the **Agent2Agent (A2A) protocol**, grounded on **Vertex AI Search**, **BigQuery Vector Search**, **Salesforce Files (2LO OAuth + SOSL)**, **GitHub Copilot MCP**, **Google Developer Knowledge MCP**, **GCP Skill Registry**, and **Vertex AI Memory Bank**, and published in **Gemini Enterprise**.

> **Documentation Navigation**
> - **[`docs/LAB_MANUAL.md`](docs/LAB_MANUAL.md)** — Complete, beginner-friendly, zero-gap step-by-step lab manual & deployment runbook (Tasks 1–8, Salesforce External Client App UI clicks, Antigravity vibecoding spec, Gemini Enterprise registration, verification, and troubleshooting).
> - **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** — Deep-dive technical architecture, ADK 2.0 graph mechanics, A2A `1.0`↔`0.3` compatibility, cross-runtime auth, and per-user Memory Bank sequence design.

---

## 1. High-Level System Architecture

When an engineer reports a production error, stack trace, or incident in **Gemini Enterprise**, the root **`code-assistant`** orchestrator (`ADK 2.0 Workflow`) extracts a focused search query via `query_extractor`, fans out **in parallel across 5 specialists**, waits at `JoinNode("merge")`, and synthesizes one source-attributed resolution via `code_assist_synthesizer` (prioritizing authoritative internal sources and official Google documentation over public community answers).

![Code Assist — Heterogeneous Enterprise Multi-Agent System Architecture](docs/images/01-system-architecture.png)

---

## 2. Specialist Fleet & Component Matrix

| Agent | Directory | Framework | Runtime | How It Is Built | Backing Data / Tools |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`code_assistant` (Root)** | [`code-assistant/`](code-assistant/) | ADK 2.0 `Workflow` | **Vertex AI Agent Runtime** + **Gemini Enterprise** | Orchestrate + `agents-cli deploy` | `load_artifacts`, `JoinNode`, 4x `RemoteA2aAgent`, in-process `manual_search_agent` |
| **`manual_search_agent`** *(in-process)* | [`code-assistant/app/agent.py`](code-assistant/app/agent.py) | Local ADK `Agent` | Agent Runtime (inside root) | Vertex AI Search + Skill Registry + MCP | `code-manuals-datastore` (16 PDF runbooks) + `using-developer-knowledge-mcp` skill + Developer Knowledge MCP |
| **`github_agent`** | [`github-agent/`](github-agent/) | ADK + MCP | **Vertex AI Agent Runtime** | Configure + `agents-cli deploy` | Hosted GitHub Copilot MCP (`search_repositories`, `search_issues`, `list_issues` read-only filter) |
| **`stackexchange_agent`** | [`stackexchange-agent/`](stackexchange-agent/) | **LangGraph** + `a2a-sdk` 1.x | **Cloud Run** *(or GKE)* | Build image + `gcloud run deploy` | Deterministic `StackExchangeTool` (`StackAPI`, no LLM), `1.0` + `0.3` compat card |
| **`bq-agent`** | [`bq-agent/`](bq-agent/) | ADK + BigQuery | **GKE Autopilot** (Terraform) | Generated with Antigravity + `agents-cli deploy` | `text-embedding-004` (768-dim) + BigQuery `VECTOR_SEARCH` (`COSINE`, `top_k=3`) on `code_assist_bugs.known_bugs` |
| **`salesforce_agent`** | [`salesforce-agent/`](salesforce-agent/) | ADK + Salesforce REST/SOSL + Memory Bank | **Cloud Run** | Configure + `agents-cli deploy` | External Client App 2LO OAuth + SOSL `ContentVersion` + `.docx`/`.pdf` excerpts + **Vertex AI Memory Bank** |

---

## 3. A2A Protocol Interoperability & Cross-Runtime Authentication

Every specialist exposes a standardized **Agent Card** (`/.well-known/agent-card.json` or `/a2a/app/.well-known/agent-card.json`) and speaks **JSON-RPC over HTTP**, while authentication adapts cleanly to each target runtime's security model:

![A2A Protocol Interoperability & Cross-Runtime Authentication](docs/images/02-a2a-auth-runtimes.png)

| Dimension | What It Means | In This Platform |
| :--- | :--- | :--- |
| **Agent Card** | JSON document at a well-known URI describing skills & RPC endpoint | Every specialist serves one dynamically |
| **Transport** | JSON-RPC over HTTP | Used by all 4 remote specialists |
| **ADK Extension vs. Standard A2A** | ADK-to-ADK callers opt into `use_legacy=False` for richer event payloads; non-ADK servers use standard A2A | `github`, `salesforce`, `bq-agent` use `use_legacy=False`; `stackexchange` uses standard client (`CleanQueryRemoteA2aAgent`) |
| **Protocol Version (`1.x` ↔ `0.3`)** | ADK pins `a2a-sdk` `0.3.x`, while `stackexchange-agent` runs `a2a-sdk` `1.x` | `stackexchange-agent` advertises both `1.0` and `0.3` `AgentInterface`s with `enable_v0_3_compat=True` |
| **Cross-Runtime Auth** | Token & IAM depend on target runtime | Agent Runtime: `GoogleADCAuth` + `roles/aiplatform.user`; Cloud Run: public (`roles/run.invoker`); GKE: public LB + Workload Identity (`bq-agent-app`) |

---

## 4. Per-User Long-Term Memory Across Stateless A2A Calls

Stateless A2A calls default to a per-conversation user ID (`A2A_USER_{context_id}`), causing specialists to forget users between chats. To enable persistent personalization across conversations, `code-assistant` forwards the caller's real identity via `user_id_meta_provider` (`{"user_id": ctx.user_id}`), and `salesforce-agent` restores that identity via `_user_scoped_request_converter` to read (`PreloadMemoryTool`) and write (`generate_memories_callback`) against a regional **Vertex AI Memory Bank** (`us-central1`):

![Per-User Long-Term Memory Across Stateless A2A Conversations](docs/images/03-memory-bank-flow.png)

---

## 5. End-to-End 8-Step Build & Deployment Roadmap

Follow **[`docs/LAB_MANUAL.md`](docs/LAB_MANUAL.md)** step by step to deploy the entire platform from scratch:

![End-to-End 8-Step Build, Deployment & Verification Roadmap](docs/images/04-deployment-roadmap.png)

---

## 6. Repository Structure

```text
.
├── README.md                          # Visual system overview, architecture & quick start
├── docs/
│   ├── images/                        # High-resolution architecture, auth, memory & roadmap PNGs
│   ├── ARCHITECTURE.md                # Deep-dive technical design, protocol & auth internals
│   └── LAB_MANUAL.md                  # Zero-gap Tasks 1-8 step-by-step build & deploy manual
├── code-assistant/                    # Root ADK 2.0 Workflow orchestrator (Agent Runtime + Gemini Enterprise)
│   ├── app/
│   │   ├── agent.py                   # 5-branch fan-out/fan-in Workflow graph
│   │   ├── auth.py                    # GoogleADCAuth httpx client + Developer Knowledge MCP headers
│   │   ├── callbacks.py               # capture_response_to_state() for RemoteA2aAgent branches
│   │   ├── app_utils/
│   │   │   ├── a2a.py                 # A2A routes + user_id_meta_provider()
│   │   │   └── clean_query_a2a.py     # CleanQueryRemoteA2aAgent for deterministic specialists
│   │   └── skills/
│   │       └── using-developer-knowledge-mcp/SKILL.md
│   └── scripts/publish_skill.py       # Create-only GCP Skill Registry publisher
├── github-agent/                      # ADK specialist -> Hosted GitHub Copilot MCP (Agent Runtime)
├── stackexchange-agent/               # LangGraph specialist -> a2a-sdk 1.x + v0.3 compat (Cloud Run / GKE)
├── bq-agent/                          # ADK specialist -> text-embedding-004 + BigQuery VECTOR_SEARCH (GKE Autopilot)
└── salesforce-agent/                  # ADK specialist -> Salesforce 2LO SOSL + Vertex AI Memory Bank (Cloud Run)
    └── scripts/create_memory_bank.py  # Idempotent regional Memory Bank provisioner
```

---

## 7. Quick Local Verification (58 Offline Unit Tests)

Clone the repo and verify every single agent's unit tests pass offline before deploying to Google Cloud:

```bash
git clone https://github.com/kenilkb/FDE-build-enterprise-agent.git
cd FDE-build-enterprise-agent

for agent in code-assistant github-agent stackexchange-agent bq-agent salesforce-agent; do
  echo "=== Running unit tests for ${agent} ==="
  (cd "${agent}" && uv run pytest tests/unit)
done
```

For full cloud provisioning, Salesforce External Client App setup, IAM grants, Gemini Enterprise publishing, and cross-session memory verification, open **[`docs/LAB_MANUAL.md`](docs/LAB_MANUAL.md)**.
