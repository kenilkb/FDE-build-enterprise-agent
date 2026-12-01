# Enterprise Multi-Agent Code Assist Platform (`FDE-build-enterprise-agent`)

An end-to-end **Enterprise Distributed Multi-Agent System** built on **Google Agent Development Kit (ADK 2.0)**, **LangGraph**, the **Agent2Agent (A2A) Protocol (`1.0` + `0.3` compatibility)**, and the **Model Context Protocol (MCP)** — deployed across **Vertex AI Agent Runtime**, **Cloud Run**, and **GKE Autopilot**, grounded on **Vertex AI Search**, **BigQuery Vector Search**, **Salesforce Files (2LO OAuth + SOSL)**, **Google Developer Knowledge MCP**, **GCP Skill Registry**, and **Vertex AI Memory Bank**, and published to **Gemini Enterprise**.

> **Documentation Navigation**
> - **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** — Deep-dive technical architecture, ADK 2.0 graph mechanics, A2A `1.0`↔`0.3` interoperability, cross-service auth, and per-user Memory Bank sequence flows.
> - **[`docs/LAB_MANUAL.md`](docs/LAB_MANUAL.md)** — Complete, zero-gap step-by-step lab manual & deployment runbook (Tasks 0–8, IAM grants, verification commands, and troubleshooting matrix).

---

## 1. High-Level Technical Architecture

When an engineer reports a production incident, stack trace, or architectural question in **Gemini Enterprise**, the root **`code-assistant`** orchestrator distills the problem into a clean search query, fans out **in parallel across five specialist agents** spanning three Google Cloud compute runtimes and six enterprise/community knowledge sources, synchronizes at a `JoinNode`, and synthesizes a single source-attributed resolution that prioritizes authoritative internal records over public community answers.

```mermaid
flowchart TD
    User["End User in Gemini Enterprise"] -->|"Authenticated Session (user_id)"| Root["code-assistant (ADK 2.0 Workflow)<br/>Vertex AI Agent Runtime"]

    subgraph RootGraph["code-assistant Internal Graph (app/agent.py)"]
        StartNode["START"] --> Extractor["query_extractor<br/>Reads uploads via load_artifacts<br/>Outputs state['clean_query']"]
        Extractor --> Manual["manual_search_agent<br/>In-Process ADK Agent"]
        Extractor -->|"A2A + ADC Bearer Token"| GHClient["RemoteA2aAgent: github_agent"]
        Extractor -->|"A2A + CleanQueryRemoteA2aAgent"| SEClient["CleanQueryRemoteA2aAgent: stackexchange_agent"]
        Extractor -->|"A2A + user_id Metadata"| SFClient["RemoteA2aAgent: salesforce_agent"]
        Extractor -->|"A2A JSON-RPC"| BQClient["RemoteA2aAgent: bug_db_agent"]

        Manual -->|"output_key='manual_findings'"| Merge["JoinNode: merge"]
        GHClient -->|"capture_response_to_state('github_findings')"| Merge
        SEClient -->|"capture_response_to_state('stackexchange_findings')"| Merge
        SFClient -->|"capture_response_to_state('salesforce_findings')"| Merge
        BQClient -->|"capture_response_to_state('bug_findings')"| Merge

        Merge --> Synth["code_assist_synthesizer<br/>Source-Prioritized Cited Resolution"]
    end

    Root --- StartNode

    subgraph KnowledgeInternal["In-Process Grounding & Skills"]
        VAIS["Vertex AI Search Datastore<br/>code-manuals-datastore (16 PDF Runbooks)"]
        SkillReg["GCP Skill Registry (us-central1)<br/>Skill: using-developer-knowledge-mcp"]
        DevMCP["Google Developer Knowledge MCP<br/>developerknowledge.googleapis.com/mcp"]
    end

    Manual --> VAIS
    Manual --> SkillReg
    Manual --> DevMCP

    subgraph RemoteSpecialists["Distributed A2A Specialist Fleet"]
        GHAgent["github-agent (ADK Python)<br/>Vertex AI Agent Runtime"]
        SEAgent["stackexchange-agent (LangGraph + a2a-sdk 1.x)<br/>Cloud Run (or GKE)"]
        SFAgent["salesforce-agent (ADK Python)<br/>Cloud Run"]
        BQAgent["bq-agent (ADK Python)<br/>GKE Autopilot + Workload Identity"]
    end

    GHClient ==>|"HTTPS + OAuth2 Bearer"| GHAgent
    SEClient ==>|"HTTPS A2A v0.3/v1.0"| SEAgent
    SFClient ==>|"HTTPS A2A + metadata.user_id"| SFAgent
    BQClient ==>|"HTTP LoadBalancer :8080"| BQAgent

    subgraph ExternalBackends["Enterprise Data & Memory Planes"]
        GHMCP["GitHub Copilot MCP Server<br/>api.githubcopilot.com/mcp (PAT)"]
        SEAPI["Stack Exchange REST API<br/>StackAPI (Deterministic, No LLM)"]
        SFOrg["Salesforce Files (ContentVersion)<br/>2LO Client-Credentials + SOSL + Docx/PDF Excerpts"]
        MemBank["Vertex AI Memory Bank (us-central1)<br/>Per-User Long-Term Memory"]
        BQTable["BigQuery VECTOR_SEARCH (us-central1)<br/>code_assist_bugs.known_bugs + text-embedding-004"]
    end

    GHAgent --> GHMCP
    SEAgent --> SEAPI
    SFAgent --> SFOrg
    SFAgent <-->|"PreloadMemoryTool + add_session_to_memory"| MemBank
    BQAgent --> BQTable
```

---

## 2. Specialist Fleet & Component Matrix

| Component | Directory | Framework | Deployment Target | Protocol / Interface | Backing Data / Tools | Auth & Identity Pattern |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Root Orchestrator** | [`code-assistant/`](code-assistant/) | ADK 2.0 (`Workflow` Graph) | **Vertex AI Agent Runtime** + **Gemini Enterprise** | ADK `/api` + A2A (`/a2a/app`) | `load_artifacts`, `VertexAiSearchTool`, `SkillToolset`, `McpToolset`, 4x `RemoteA2aAgent` | Runtime SA (`gcp-sa-aiplatform-re`) with `roles/aiplatform.user` & `roles/discoveryengine.viewer` |
| **Manual & Docs Specialist** *(in-process)* | [`code-assistant/app/agent.py`](code-assistant/app/agent.py) | ADK `Agent` | Runs inside `code-assistant` | ADK `output_key="manual_findings"` | Vertex AI Search (`code-manuals-datastore`) + GCP Skill Registry + Developer Knowledge MCP | Ambient ADC OAuth2 Bearer token + `X-Goog-User-Project` header |
| **GitHub Specialist** | [`github-agent/`](github-agent/) | ADK Python | **Vertex AI Agent Runtime** | A2A (`use_legacy=False`) at `/api/a2a/app/.well-known/agent-card.json` | Hosted GitHub MCP (`search_repositories`, `search_issues`, `list_issues` read-only filter) | Inbound: Google OAuth2 (`GoogleADCAuth`). Outbound: GitHub PAT (`Bearer`) |
| **Stack Exchange Specialist** | [`stackexchange-agent/`](stackexchange-agent/) | **LangGraph** (`StateGraph`, No LLM) | **Cloud Run** *(or GKE)* | `a2a-sdk` 1.x advertising **both `1.0` and `0.3`** JSON-RPC (`enable_v0_3_compat=True`) | LangChain `StackExchangeTool` (`StackAPI`) | Public A2A service; invoked via `CleanQueryRemoteA2aAgent` |
| **Bug DB Specialist** | [`bq-agent/`](bq-agent/) | ADK Python (`acli 1.16.0`) | **GKE Autopilot** (Terraform-managed) | A2A (`1.0` + `0.3`) on External `LoadBalancer` `:8080` | `text-embedding-004` (768-dim) + BigQuery `VECTOR_SEARCH` (`COSINE`, `top_k=3`) on `code_assist_bugs.known_bugs` | GKE **Workload Identity** → GSA `bq-agent-app` (`bigquery.jobUser`, `bigquery.dataViewer`, `aiplatform.user`) |
| **Salesforce Specialist** | [`salesforce-agent/`](salesforce-agent/) | ADK Python + **Memory Bank** | **Cloud Run** | A2A (`use_legacy=False`) + custom `_user_scoped_request_converter` | Salesforce 2LO OAuth + SOSL `ContentVersion` search + `.docx`/`.pdf` snippet extraction + **Vertex AI Memory Bank** | Inbound: `allUsers` (`roles/run.invoker`) + forwarded `metadata.user_id`. Outbound: 2LO `client_credentials` + ADC for Memory Bank |

---

## 3. End-to-End Orchestration & Memory Workflow

```mermaid
sequenceDiagram
    autonumber
    actor Eng as Engineer (Gemini Enterprise)
    participant Root as code-assistant (Agent Runtime)
    participant QE as query_extractor
    participant Spec as 5 Parallel Branches (Manual, GitHub, StackExchange, BugDB, Salesforce)
    participant SF as salesforce-agent (Cloud Run)
    participant MB as Vertex AI Memory Bank (us-central1)
    participant Synth as code_assist_synthesizer

    Eng->>Root: Reports error / stack trace (authenticated as user_id)
    Root->>QE: START -> query_extractor (reads attachments via load_artifacts)
    QE-->>Root: Writes concise key-term query to state["clean_query"]

    par Parallel 5-Way Fan-Out
        Root->>Spec: manual_search_agent -> VAIS Handbook + Skill Registry + Dev Knowledge MCP
        Root->>Spec: github_agent -> Agent Runtime A2A (GoogleADCAuth) -> GitHub MCP
        Root->>Spec: stackexchange_agent -> CleanQueryRemoteA2aAgent -> LangGraph StackAPI
        Root->>Spec: bug_db_agent -> GKE LoadBalancer A2A -> BigQuery VECTOR_SEARCH
        Root->>SF: salesforce_agent -> A2A message/send + metadata={"user_id": ctx.user_id}
        SF->>MB: PreloadMemoryTool retrieves durable facts for {app_name, user_id}
        MB-->>SF: Returns user team & technology preferences (e.g., Payments / Spanner)
        SF->>SF: 2LO OAuth + SOSL search + top-5 .docx/.pdf excerpt extraction
        SF-->>Root: A2A response -> capture_response_to_state("salesforce_findings")
        SF-)MB: after_agent_callback: add_session_to_memory() (async fact extraction)
    end

    Spec-->>Root: JoinNode ("merge") synchronizes all 5 branches
    Root->>Synth: Blends {bug_findings?}, {manual_findings?}, {salesforce_findings?}, {github_findings?}, {stackexchange_findings?}
    Synth-->>Eng: Single cited resolution (Internal & Official Google Docs prioritized over Community)
```

---

## 4. Repository Structure

```text
.
├── README.md                          # System overview, architecture diagrams & quick start
├── docs/
│   ├── ARCHITECTURE.md                # Deep-dive design, protocol internals & auth/memory patterns
│   └── LAB_MANUAL.md                  # Zero-gap step-by-step build, deploy & verification manual
├── code-assistant/                    # Root ADK 2.0 Workflow orchestrator (Agent Runtime + Gemini Enterprise)
│   ├── app/
│   │   ├── agent.py                   # 5-branch fan-out/fan-in Workflow graph
│   │   ├── auth.py                    # GoogleADCAuth httpx client + Developer Knowledge MCP headers
│   │   ├── callbacks.py               # capture_response_to_state() for RemoteA2aAgent branches
│   │   ├── app_utils/
│   │   │   ├── a2a.py                 # A2A server routes + user_id_meta_provider()
│   │   │   └── clean_query_a2a.py     # CleanQueryRemoteA2aAgent for deterministic specialists
│   │   └── skills/
│   │       └── using-developer-knowledge-mcp/SKILL.md
│   └── scripts/
│       └── publish_skill.py           # Idempotent create-only GCP Skill Registry publisher
├── github-agent/                      # ADK specialist -> Hosted GitHub Copilot MCP (Agent Runtime)
├── stackexchange-agent/               # LangGraph deterministic specialist -> a2a-sdk 1.x + v0.3 compat (Cloud Run / GKE)
├── bq-agent/                          # ADK specialist -> text-embedding-004 + BigQuery VECTOR_SEARCH (GKE Autopilot)
└── salesforce-agent/                  # ADK specialist -> Salesforce 2LO SOSL + Vertex AI Memory Bank (Cloud Run)
    └── scripts/
        └── create_memory_bank.py      # Idempotent regional Memory Bank provisioner
```

---

## 5. Local Verification (Offline Unit Test Suite)

Every agent ships with offline unit tests verifying graph topology, A2A request/card compatibility, credential handling, tool error resilience, and Memory Bank user scoping:

```bash
for agent in code-assistant github-agent stackexchange-agent bq-agent salesforce-agent; do
  echo "=== Running unit tests for ${agent} ==="
  (cd "${agent}" && uv run pytest tests/unit)
done
```

For full cloud provisioning, IAM setup, deployment, and end-to-end testing instructions, follow **[`docs/LAB_MANUAL.md`](docs/LAB_MANUAL.md)**.
