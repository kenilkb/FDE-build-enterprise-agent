# Step-by-Step Lab Manual & Complete Deployment Runbook

This manual walks you from a **fresh clone** of `FDE-build-enterprise-agent` to a **fully deployed, production-ready Enterprise Multi-Agent System** on Google Cloud — written so that any developer, fresher, or operator can execute every step in order with **zero gaps** and **zero guesswork**.

---

## Overview of What You Will Deploy

```mermaid
flowchart LR
    T0["Step 0: Bootstrap<br/>Tools, Auth & APIs"] --> T1["Step 1: Knowledge Base<br/>Vertex AI Search + Skill Registry"]
    T1 --> T2["Step 2: github-agent<br/>Agent Runtime + GitHub MCP"]
    T2 --> T3["Step 3: stackexchange-agent<br/>Cloud Run + LangGraph A2A"]
    T3 --> T4["Step 4: bq-agent<br/>GKE Autopilot + BigQuery Vector Search"]
    T4 --> T5["Step 5: salesforce-agent + Memory Bank<br/>Cloud Run + 2LO SOSL + Vertex Memory"]
    T5 --> T6["Step 6: code-assistant Root<br/>Agent Runtime + Gemini Enterprise"]
    T6 --> T7["Step 7: End-to-End Verification<br/>CLI & Gemini Enterprise Recall Tests"]
```

| Order | Service | Runtime | Purpose |
| :---: | :--- | :--- | :--- |
| **1** | **Engineering Handbook + Skill** | Vertex AI Search + GCP Skill Registry | Indexes internal PDF runbooks and publishes the `using-developer-knowledge-mcp` skill |
| **2** | **`github-agent`** | Vertex AI Agent Runtime | Searches GitHub repos/issues/PRs via the hosted GitHub Copilot MCP server |
| **3** | **`stackexchange-agent`** | Cloud Run *(or GKE)* | Deterministic LangGraph A2A specialist (`a2a-sdk` 1.x + `0.3` compat) searching Stack Exchange |
| **4** | **`bq-agent`** | GKE Autopilot (Terraform) | Semantic vector search (`text-embedding-004` + BigQuery `VECTOR_SEARCH`) over past incidents |
| **5** | **`salesforce-agent` + Memory Bank** | Cloud Run + Vertex AI Memory Bank | Searches Salesforce Files (ADRs/policies) via 2-legged OAuth SOSL and remembers per-user context across sessions |
| **6** | **`code-assistant`** *(Root)* | Vertex AI Agent Runtime + Gemini Enterprise | ADK 2.0 `Workflow` graph orchestrating all 5 specialists in parallel and synthesizing one cited fix |

---

## Prerequisites Checklist (Before You Start)

Gather the following values before starting (keep them in a private local scratchpad — **never commit secrets to Git**):

1. **Google Cloud Project** with Billing enabled:
   - `PROJECT_ID`: Your GCP Project ID (for example, `my-enterprise-agents-dev`)
   - `REGION`: `us-central1`
2. **GitHub Personal Access Token (PAT)** *(read-only is sufficient)*:
   - Generate at <https://github.com/settings/tokens> (Classic token with `public_repo` or `repo` + `read:org`, or Fine-grained token with `Contents: Read-only`, `Issues: Read-only`, `Metadata: Read-only`).
3. **Salesforce Developer Org + Connected App / External Client App**:
   - `SALESFORCE_DOMAIN`: Your org's My Domain host without `https://` (e.g., `myorg-dev-ed.develop.my.salesforce.com`)
   - `SALESFORCE_CLIENT_ID`: Consumer Key (with **Client Credentials Flow** enabled and a **Run-As User** assigned *Query All Files* + *View All Data*)
   - `SALESFORCE_CLIENT_SECRET`: Consumer Secret
4. **Data Assets in Your GCP Project** *(see Appendix A if bootstrapping a brand-new project from scratch)*:
   - **BigQuery Table**: `${PROJECT_ID}.code_assist_bugs.known_bugs` in `us-central1` (`bug_id`, `title`, `description`, `resolution`, `description_embedding` 768-dim `FLOAT64` REPEATED)
   - **GCS Bucket**: `gs://${PROJECT_ID}-bucket/code_manuals/*` containing your PDF engineering runbooks
   - **Salesforce Files**: ADR/policy `.docx` or `.pdf` files uploaded under **App Launcher -> Files -> Upload Files** in your Salesforce org (note: Salesforce's SOSL full-text index takes ~15 minutes after upload)

---

## Step 0: Clone Repository, Install Tooling & Authenticate

Open **Google Cloud Shell** (or a Linux/macOS terminal) and run:

```bash
# 1. Clone the repository
git clone https://github.com/kenilkb/FDE-build-enterprise-agent.git ~/agents
cd ~/agents

# 2. Set core environment variables (save to ~/.bashrc so new tabs inherit them)
export PROJECT_ID="YOUR_GCP_PROJECT_ID"
export REGION="us-central1"
export PATH="${HOME}/.local/bin:${PATH}"

cat << 'EOF' >> ~/.bashrc
export PATH="${HOME}/.local/bin:${PATH}"
EOF
echo "export PROJECT_ID='${PROJECT_ID}'" >> ~/.bashrc
echo "export REGION='${REGION}'" >> ~/.bashrc

# 3. Authenticate gcloud CLI and Application Default Credentials (ADC)
gcloud auth login
gcloud auth application-default login
gcloud config set project "${PROJECT_ID}"

export PROJECT_NUMBER=$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')
echo "Project ID: ${PROJECT_ID} | Project Number: ${PROJECT_NUMBER}"
```

### Install `uv`, `agents-cli`, `terraform`, and `kubectl`

```bash
# Install uv (if not already installed)
command -v uv >/dev/null 2>&1 || (curl -LsSf https://astral.sh/uv/install.sh | sh)

# Install Google Agents CLI
uv tool install google-agents-cli
agents-cli info

# Install Terraform & GKE auth plugin (Debian/Ubuntu / Cloud Shell)
if ! command -v terraform >/dev/null 2>&1; then
  wget -O - https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(grep -oP '(?<=UBUNTU_CODENAME=).*' /etc/os-release || lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/hashicorp.list
  sudo apt-get update && sudo apt-get install -y terraform
fi
sudo apt-get install -y kubectl google-cloud-cli-gke-gcloud-auth-plugin
```

### Enable Required Google Cloud APIs

```bash
gcloud services enable \
  aiplatform.googleapis.com \
  discoveryengine.googleapis.com \
  developerknowledge.googleapis.com \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  container.googleapis.com \
  bigquery.googleapis.com \
  secretmanager.googleapis.com \
  --project="${PROJECT_ID}"
```

### Sanity-Check All Offline Unit Tests

Verify all 58 unit tests pass across all five agents before deploying anything:

```bash
cd ~/agents
for agent in code-assistant github-agent stackexchange-agent bq-agent salesforce-agent; do
  echo "=== Testing ${agent} ==="
  (cd "${agent}" && uv run pytest tests/unit)
done
```

---

## Step 1: Provision Vertex AI Search Datastore & Publish Agent Skill

The root agent's `manual_search_agent` branch uses two managed knowledge resources:
1. A **Vertex AI Search** datastore (`code-manuals-datastore`) indexing your engineering runbooks.
2. The **`using-developer-knowledge-mcp`** skill published in the **GCP Skill Registry** (`us-central1`).

### 1.1 Create the Vertex AI Search Datastore & Import Engineering Manuals

```bash
# Create the unstructured search datastore in global location
curl -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  -H "X-Goog-User-Project: ${PROJECT_ID}" \
  "https://discoveryengine.googleapis.com/v1/projects/${PROJECT_ID}/locations/global/collections/default_collection/dataStores?dataStoreId=code-manuals-datastore" \
  -d '{
    "displayName": "Code manuals",
    "industryVertical": "GENERIC",
    "solutionTypes": ["SOLUTION_TYPE_SEARCH"],
    "contentConfig": "CONTENT_REQUIRED"
  }'

# Import PDF runbooks from Cloud Storage into the datastore
curl -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  -H "X-Goog-User-Project: ${PROJECT_ID}" \
  "https://discoveryengine.googleapis.com/v1/projects/${PROJECT_ID}/locations/global/collections/default_collection/dataStores/code-manuals-datastore/branches/0/documents:import" \
  -d '{
    "reconciliationMode": "INCREMENTAL",
    "gcsSource": {
      "inputUris": ["gs://'"${PROJECT_ID}"'-bucket/code_manuals/*"],
      "dataSchema": "content"
    }
  }'
```

### 1.2 Publish the `using-developer-knowledge-mcp` Skill to GCP Skill Registry

```bash
cd ~/agents/code-assistant
uv run python scripts/publish_skill.py \
  --project "${PROJECT_ID}" \
  --location "${REGION}"
```

> **Expected Output:** `Published skill: projects/<PROJECT_ID>/locations/us-central1/skills/using-developer-knowledge-mcp` (or `Skill already exists, leaving it unchanged` on re-runs).

---

## Step 2: Deploy `github-agent` (Vertex AI Agent Runtime + GitHub MCP)

### 2.1 Create `github-agent/.env`

Replace `YOUR_GITHUB_PAT` with your real GitHub Personal Access Token:

```bash
cd ~/agents/github-agent
cat << EOF > .env
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
GOOGLE_GENAI_USE_VERTEXAI=True
MODEL=gemini-3.5-flash
GITHUB_PERSONAL_ACCESS_TOKEN=YOUR_GITHUB_PAT
GITHUB_MCP_URL=https://api.githubcopilot.com/mcp/
EOF
```

### 2.2 Deploy to Vertex AI Agent Runtime

```bash
cd ~/agents/github-agent
agents-cli deploy --project "${PROJECT_ID}" --no-confirm-project --no-wait \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"
```

Poll until deployment completes (~5–8 minutes):

```bash
agents-cli deploy --status --project "${PROJECT_ID}" --no-confirm-project
```

### 2.3 Export & Verify `GITHUB_AGENT_URL`

Copy the **Agent Card URL** printed by `agents-cli deploy --status` (ending in `/api/a2a/app/.well-known/agent-card.json`):

```bash
export GITHUB_AGENT_URL="PASTE_PRINTED_GITHUB_AGENT_CARD_URL_HERE"
echo "export GITHUB_AGENT_URL='${GITHUB_AGENT_URL}'" >> ~/.bashrc

# Verify authenticated Agent Card (Agent Runtime requires an OAuth Bearer token!)
curl -sS -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "${GITHUB_AGENT_URL}" | python3 -m json.tool

# Smoke-test a live query against the deployed engine
export GITHUB_ENGINE_URL=$(echo "${GITHUB_AGENT_URL}" | sed -E 's#/reasoningEngines/v1/#/v1/#; s#/api/.*##')
agents-cli run --url "${GITHUB_ENGINE_URL}" --mode adk "Find the google/adk-python repository"
```

---

## Step 3: Deploy `stackexchange-agent` (LangGraph on Cloud Run)

`stackexchange-agent` is a deterministic LangGraph A2A server (`a2a-sdk` 1.x with `0.3` backward compatibility). No API keys or `.env` secrets are required.

### 3.1 Create Artifact Registry Repo (if not yet created) & Build Image

```bash
cd ~/agents/stackexchange-agent

# Create Docker repository if it does not exist yet
gcloud artifacts repositories describe agents --location="${REGION}" --project="${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud artifacts repositories create agents \
    --repository-format=docker \
    --location="${REGION}" \
    --project="${PROJECT_ID}"

# Build container image via Cloud Build
gcloud builds submit \
  --tag "${REGION}-docker.pkg.dev/${PROJECT_ID}/agents/stackexchange-agent:latest" \
  --project="${PROJECT_ID}" \
  ~/agents/stackexchange-agent
```

### 3.2 Deploy to Cloud Run & Set `PUBLIC_URL`

```bash
gcloud run deploy stackexchange-agent \
  --image "${REGION}-docker.pkg.dev/${PROJECT_ID}/agents/stackexchange-agent:latest" \
  --region "${REGION}" \
  --project "${PROJECT_ID}" \
  --allow-unauthenticated \
  --port 8080

# Set PUBLIC_URL so /.well-known/agent-card.json advertises the reachable HTTPS endpoint
export SE_URL=$(gcloud run services describe stackexchange-agent \
  --region "${REGION}" --project "${PROJECT_ID}" --format='value(status.url)')

gcloud run services update stackexchange-agent \
  --region "${REGION}" \
  --project "${PROJECT_ID}" \
  --set-env-vars "PUBLIC_URL=${SE_URL}"

export STACKEXCHANGE_AGENT_URL="${SE_URL}/.well-known/agent-card.json"
echo "export STACKEXCHANGE_AGENT_URL='${STACKEXCHANGE_AGENT_URL}'" >> ~/.bashrc
```

### 3.3 Verify `STACKEXCHANGE_AGENT_URL`

```bash
curl -sS "${STACKEXCHANGE_AGENT_URL}" | python3 -m json.tool
```

> Confirm the JSON contains `"supportedInterfaces"` with **both** `"1.0"` and `"0.3"`, plus a top-level `"url": "https://.../a2a/jsonrpc"`.

---

## Step 4: Deploy `bq-agent` (BigQuery Vector Search on GKE Autopilot)

### 4.1 Create `bq-agent/.env` & Configure Terraform Project Variable

```bash
cd ~/agents/bq-agent
cat << EOF > .env
GOOGLE_GENAI_USE_ENTERPRISE=true
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
MODEL=gemini-3.5-flash
BQ_DATASET=code_assist_bugs
BQ_TABLE=known_bugs
BQ_LOCATION=us-central1
EMBEDDING_MODEL=text-embedding-004
EOF

sed -i "s/project_id = .*/project_id = \"${PROJECT_ID}\"/" \
  deployment/terraform/single-project/vars/env.tfvars
```

### 4.2 Deploy GKE Autopilot Infrastructure & Container via `agents-cli`

```bash
cd ~/agents/bq-agent
agents-cli deploy --project "${PROJECT_ID}" --region "${REGION}" --no-confirm-project
```

### 4.3 Grant BigQuery & Vertex AI Permissions to the Workload Identity Service Account

`bq-agent` runs on GKE using Workload Identity bound to `bq-agent-app@${PROJECT_ID}.iam.gserviceaccount.com`. Grant read-only BigQuery + Vertex AI embedding access:

```bash
gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:bq-agent-app@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.jobUser"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:bq-agent-app@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/bigquery.dataViewer"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:bq-agent-app@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/aiplatform.user"
```

### 4.4 Export & Verify `BQ_AGENT_URL`

```bash
gcloud container clusters get-credentials bq-agent --region="${REGION}" --project="${PROJECT_ID}"
export BQ_EXTERNAL_IP=$(kubectl get svc bq-agent -n bq-agent -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
export BQ_AGENT_URL="http://${BQ_EXTERNAL_IP}:8080/a2a/app/.well-known/agent-card.json"
echo "export BQ_AGENT_URL='${BQ_AGENT_URL}'" >> ~/.bashrc

# Verify card and run live A2A query
curl -sS "${BQ_AGENT_URL}" | python3 -m json.tool
cd ~/agents/bq-agent
agents-cli run --url "http://${BQ_EXTERNAL_IP}:8080" --mode a2a \
  "Have we seen a memory leak in a background worker before?"
```

---

## Step 5: Provision Vertex AI Memory Bank & Deploy `salesforce-agent` (Cloud Run)

### 5.1 Provision the Regional Vertex AI Memory Bank (Idempotent)

> **Critical:** Memory Bank uses a **regional** endpoint (`us-central1`). Never set `MEMORY_BANK_LOCATION=global` — the global endpoint does not serve Memory Bank and returns `404`. Also ensure variables are passed **inline** (with `\`) or via `export` so child `uv run` processes receive them.

```bash
cd ~/agents/salesforce-agent

GOOGLE_CLOUD_PROJECT="${PROJECT_ID}" \
MEMORY_BANK_LOCATION="us-central1" \
uv run python scripts/create_memory_bank.py
```

Copy the printed `MEMORY_BANK_ID=<numeric_id>` value:

```bash
export MEMORY_BANK_ID="PASTE_PRINTED_MEMORY_BANK_ID_HERE"
```

### 5.2 Create `salesforce-agent/.env`

Fill in your Salesforce Connected App `SALESFORCE_DOMAIN`, `SALESFORCE_CLIENT_ID`, and `SALESFORCE_CLIENT_SECRET`:

```bash
cd ~/agents/salesforce-agent
cat << EOF > .env
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
GOOGLE_GENAI_USE_VERTEXAI=True
MODEL=gemini-3.5-flash
SALESFORCE_DOMAIN=YOUR_SALESFORCE_MY_DOMAIN_HOST
SALESFORCE_CLIENT_ID=YOUR_SALESFORCE_CONSUMER_KEY
SALESFORCE_CLIENT_SECRET=YOUR_SALESFORCE_CONSUMER_SECRET
MEMORY_BANK_ID=${MEMORY_BANK_ID}
MEMORY_BANK_LOCATION=us-central1
EOF
```

### 5.3 Deploy `salesforce-agent` to Cloud Run & Grant Public Invoker Access

> **Important:** Every `agents-cli deploy` to Cloud Run resets the service's IAM policy to authenticated-only by default. Always re-apply `roles/run.invoker` after redeploying `salesforce-agent`.

```bash
cd ~/agents/salesforce-agent
agents-cli deploy --project "${PROJECT_ID}" --region "${REGION}" --no-confirm-project \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"

gcloud run services add-iam-policy-binding salesforce-agent \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --member="allUsers" \
  --role="roles/run.invoker"
```

### 5.4 Export & Verify `SALESFORCE_AGENT_URL`

```bash
export SF_URL=$(gcloud run services describe salesforce-agent \
  --region "${REGION}" --project "${PROJECT_ID}" --format='value(status.url)')
export SALESFORCE_AGENT_URL="${SF_URL}/a2a/app/.well-known/agent-card.json"
echo "export SALESFORCE_AGENT_URL='${SALESFORCE_AGENT_URL}'" >> ~/.bashrc

curl -sS "${SALESFORCE_AGENT_URL}" | python3 -m json.tool
agents-cli run --url "${SF_URL}" --mode a2a "ADR-007"
```

---

## Step 6: Deploy Root `code-assistant` Orchestrator & Publish to Gemini Enterprise

### 6.1 Create `code-assistant/.env` & Verify No Blank Specialist URLs

```bash
cd ~/agents/code-assistant
cat << EOF > .env
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
GOOGLE_GENAI_USE_VERTEXAI=True
MODEL=gemini-3.5-flash
DATASTORE_ID=code-manuals-datastore
DEVELOPER_KNOWLEDGE_MCP_URL=https://developerknowledge.googleapis.com/mcp
SKILL_REGISTRY_LOCATION=us-central1
GITHUB_AGENT_URL=${GITHUB_AGENT_URL}
STACKEXCHANGE_AGENT_URL=${STACKEXCHANGE_AGENT_URL}
SALESFORCE_AGENT_URL=${SALESFORCE_AGENT_URL}
BQ_AGENT_URL=${BQ_AGENT_URL}
EOF

# Sanity check: ensure none of the four specialist URLs are blank or placeholders
grep -E '_AGENT_URL=' .env
```

### 6.2 Provision Agent Runtime Service Agent & Grant Cross-Service IAM Roles

The root `code-assistant` executes on Agent Runtime as `service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com`. Grant it permission to invoke `github-agent` on Agent Runtime (`roles/aiplatform.user`) and search Vertex AI Search (`roles/discoveryengine.viewer`):

```bash
gcloud beta services identity create \
  --service=aiplatform.googleapis.com \
  --project="${PROJECT_ID}"

export PROJECT_NUMBER=$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --role="roles/aiplatform.user"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --role="roles/discoveryengine.viewer"
```

### 6.3 Deploy `code-assistant` to Vertex AI Agent Runtime

```bash
cd ~/agents/code-assistant
rm -rf .venv
agents-cli deploy --project "${PROJECT_ID}" --no-confirm-project --no-wait \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"

# Poll every ~60s until it prints "✅ Deployment successful!"
agents-cli deploy --status --project "${PROJECT_ID}" --no-confirm-project
```

### 6.4 Register `code-assistant` in Gemini Enterprise

Replace `enterprise-app` below if your Gemini Enterprise app engine ID has a different name:

```bash
cd ~/agents/code-assistant
export PROJECT_NUMBER=$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')

agents-cli publish gemini-enterprise \
  --gemini-enterprise-app-id "projects/${PROJECT_NUMBER}/locations/global/collections/default_collection/engines/enterprise-app" \
  --display-name "Code Assist" \
  --description "Researches a production error across a bug database, the engineering handbook, Salesforce, GitHub, and Stack Exchange, and returns one cited fix."
```

---

## Step 7: End-to-End Verification (Multi-Agent Fan-Out + Cross-Session Memory)

### 7.1 Verify via Terminal (`agents-cli run`)

1. **Store a durable user fact (Conversation 1):**
   ```bash
   cd ~/agents/salesforce-agent
   agents-cli run "I'm on the Payments team and I only care about Spanner documents."
   ```
2. **Wait ~60 seconds** for Vertex AI Memory Bank's background model extraction to persist the memory.
3. **Start a brand-new conversation and test recall (Conversation 2):**
   ```bash
   cd ~/agents/salesforce-agent
   agents-cli run "What team am I on and which architecture documents are relevant to me?"
   ```

### 7.2 Verify in Gemini Enterprise UI (End-to-End A2A `user_id` Propagation)

1. Open **Gemini Enterprise** in the Google Cloud Console and select **Code Assist**.
2. **Conversation 1:** Send:
   > `I'm on the Payments team and I only care about Spanner documents.`
3. Wait **~60 seconds**, click **New Chat** (new conversation / new A2A `context_id`), and ask a related question without repeating your team or database preference (e.g., *"Which ADRs or policies should my team review before changing our database connection pool?"*).
4. Confirm the synthesized answer recalls your **Payments / Spanner** context via `user_id_meta_provider` -> `_user_scoped_request_converter` -> `PreloadMemoryTool` and cites each source (*Bug Database, Engineering Handbook, Official Google Docs, Salesforce, GitHub, Stack Exchange*).

---

## Step 8: Troubleshooting & Common Gotchas Reference

| Symptom / Error | Root Cause | Exact Fix |
| :--- | :--- | :--- |
| `SystemExit: Set GOOGLE_CLOUD_PROJECT.` when running `create_memory_bank.py` | Putting `GOOGLE_CLOUD_PROJECT=...` on its own line without `export` or `\` sets a shell-local variable that is **not** passed to `uv run`. | Prefix with `export` or use `\` line continuations on the same command as `uv run python scripts/create_memory_bank.py`. |
| `404 Not Found` on Memory Bank `memories` subresource | `MEMORY_BANK_LOCATION` was set to `global`. | Keep `MEMORY_BANK_LOCATION=us-central1` (regional) even while `GOOGLE_CLOUD_LOCATION=global` for Gemini 3.5. |
| `VertexAiMemoryBankService` warning or `400/404` on `reasoningEngines/projects/...` | Full resource path (`projects/.../reasoningEngines/123`) was put in `MEMORY_BANK_ID`. | Set `MEMORY_BANK_ID` to **only the numeric ID** (`123`, i.e., `name.split('/')[-1]`). |
| `A deployment operation is already in progress` on `agents-cli deploy` | A previous `--no-wait` deploy finished on GCP, but `deployment_metadata.json` still holds `pending_operation`. | Run `agents-cli deploy --status --project ${PROJECT_ID} --no-confirm-project` once to finalize metadata, then re-run `agents-cli deploy`. |
| `403 Forbidden` calling `salesforce-agent` after redeploy | Redeploying Cloud Run via `agents-cli deploy` resets unauthenticated access. | Re-run `gcloud run services add-iam-policy-binding salesforce-agent --region=${REGION} --member=allUsers --role=roles/run.invoker`. |
| `401 UNAUTHENTICATED (CREDENTIALS_MISSING)` curling `GITHUB_AGENT_URL` | Agent Runtime endpoints are always IAM-protected. | Pass `-H "Authorization: Bearer $(gcloud auth print-access-token)"` in `curl`, and ensure `service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com` has `roles/aiplatform.user`. |
| `service account info is missing 'email' field` during `agents-cli deploy` | Local Application Default Credentials (ADC) token expired in Cloud Shell. | Run `gcloud auth application-default login` (and `gcloud auth login` if prompted), then retry. |
| Uploaded Salesforce `.docx`/`.pdf` files return empty SOSL results immediately | Salesforce's asynchronous file content search indexer lags **~15 minutes** after upload. | Confirm upload via SOQL (`SELECT COUNT() FROM ContentVersion`), ensure the Connected App's Run-As User has **Query All Files**, and wait ~15 minutes. |
| Memory saved via `agents-cli run` doesn't appear in Gemini Enterprise | Memory Bank scopes facts per `{app_name, user_id}`; CLI uses `user_id="cli-user"` while Gemini Enterprise uses your Google account ID. | State the preference once inside Gemini Enterprise so it is stored under your Gemini Enterprise `user_id`. |

---

## Appendix A: Bootstrapping Data Assets on a Brand-New Non-Lab GCP Project

If you are deploying into your own fresh GCP project outside the pre-seeded lab environment:

1. **GCS Engineering Manuals Bucket**:
   ```bash
   gcloud storage buckets create "gs://${PROJECT_ID}-bucket" --location="${REGION}" --project="${PROJECT_ID}"
   gcloud storage cp /path/to/your/runbooks/*.pdf "gs://${PROJECT_ID}-bucket/code_manuals/"
   ```
2. **BigQuery `code_assist_bugs.known_bugs` Table**:
   Create dataset `code_assist_bugs` in `us-central1` and table `known_bugs` with schema:
   ```sql
   CREATE SCHEMA IF NOT EXISTS `code_assist_bugs` OPTIONS (location = 'us-central1');

   CREATE TABLE IF NOT EXISTS `code_assist_bugs.known_bugs` (
     bug_id STRING NOT NULL,
     title STRING NOT NULL,
     description STRING NOT NULL,
     resolution STRING NOT NULL,
     description_embedding ARRAY<FLOAT64>
   );
   ```
   Populate `description_embedding` using `text-embedding-004` (`768` dimensions, `task_type="RETRIEVAL_DOCUMENT"`) in `us-central1`.
