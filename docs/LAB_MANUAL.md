# Step-by-Step Lab Manual & Complete Production Runbook (`Code Assist`)

This manual is a **complete, self-contained, beginner-friendly guide** to building, deploying, wiring, and verifying the **Enterprise Heterogeneous Multi-Agent Code Assist System** from a fresh clone of [`FDE-build-enterprise-agent`](https://github.com/kenilkb/FDE-build-enterprise-agent). Every UI click, terminal command, IAM grant, verification check, and troubleshooting pitfall is documented in exact order with **zero gaps**.

---

## Visual Architecture & 8-Step Roadmap

![Code Assist — Heterogeneous Enterprise Multi-Agent System Architecture](images/01-system-architecture.png)

![End-to-End 8-Step Build, Deployment & Verification Roadmap](images/04-deployment-roadmap.png)

| Task | Component | Framework | Runtime | What You Accomplish |
| :---: | :--- | :--- | :--- | :--- |
| **Prereq** | **Salesforce Developer Org** | Salesforce Files + External Client App | Salesforce Cloud | Create free Developer Edition org and upload ADR/policy documents |
| **Task 1** | **Environment & Grounding** | `agents-cli` + Vertex AI Search | Cloud Shell + Global VAIS | Install tools, set ADC, create `code-manuals-datastore` and import 16 PDF runbooks |
| **Task 2** | **`github-agent`** | ADK Python + Hosted GitHub MCP | **Vertex AI Agent Runtime** | Configure PAT + read-only `McpToolset`, deploy via `agents-cli`, test authenticated A2A card |
| **Task 3** | **`stackexchange-agent`** | **LangGraph** + `a2a-sdk` 1.x | **Cloud Run** | Deterministic LangGraph node + dual `1.0`/`0.3` compat card, Cloud Build + Cloud Run + `PUBLIC_URL` |
| **Task 4** | **`bq-agent`** | ADK Python + BigQuery `VECTOR_SEARCH` | **GKE Autopilot** | Terraform + GKE Autopilot + Workload Identity (`bq-agent-app`) + `text-embedding-004` semantic search |
| **Task 5** | **`code-assistant` (Root)** | ADK 2.0 `Workflow` Graph | Local Playground | Wire `GoogleADCAuth`, `capture_response_to_state`, 5-way fan-out + `JoinNode`, publish Skill Registry skill |
| **Task 6** | **Root Deploy & Catalog** | Vertex AI Agent Runtime + **Gemini Enterprise** | Agent Runtime + Web App | Deploy root, grant `aiplatform.user` & `discoveryengine.viewer`, create `enterprise-app`, publish & share |
| **Task 7** | **`salesforce-agent`** | ADK Python + 2LO OAuth + SOSL | **Cloud Run** | Create External Client App (Client Credentials + Run-As user), deploy to Cloud Run, rewire root |
| **Task 8** | **Long-Term Memory** | **Vertex AI Memory Bank** (`us-central1`) | Agent Engine + A2A Metadata | Provision regional Memory Bank, forward `user_id` over A2A, verify cross-conversation recall |

---

## Prerequisites: External Accounts & Data Assets

Prepare these accounts and values before starting (**keep all credentials in a private local `.env` or secret vault — never commit them to Git**):

### A. Google Cloud Project
- A GCP project with Billing enabled (`PROJECT_ID`, e.g., `my-enterprise-agents-dev`) and region `REGION=us-central1`.
- **Pre-seeded data assets** *(if deploying on a brand-new project outside Qwiklabs, see Appendix A at the end of this guide)*:
  - GCS bucket `gs://${PROJECT_ID}-bucket/code_manuals/` with PDF engineering manuals.
  - BigQuery table `${PROJECT_ID}.code_assist_bugs.known_bugs` (`us-central1`, 768-dim `text-embedding-004` embeddings).

### B. Free Salesforce Developer Edition Org + Document Upload
1. Sign up for a free **Salesforce Developer Edition** org at <https://developer.salesforce.com/signup>, click **Verify Account** in the activation email, and set your password.
2. Obtain your org's ADR/policy documents (e.g., `Salesforce_documents.zip` — in the lab environment, copy via `gcloud storage cp gs://l400-academy-data-science/l400-apex-001/Salesforce_documents.zip .`, download, and unzip).
3. In Salesforce, open the **App Launcher** (`⋮⋮⋮`) -> search **Files** -> select **Files** -> click **Upload Files** and upload all extracted `.docx`/`.pdf` documents.
   > **Note:** Salesforce indexes uploaded file content asynchronously (~10–15 minutes) before SOSL full-text search finds them. Uploading early ensures indexing completes before Task 7.

### C. GitHub Personal Access Token (Classic)
1. Open <https://github.com/settings/tokens> -> **Generate new token -> Generate new token (classic)**.
2. Note: `code-assist-lab`. Select scopes: **`repo`** and **`read:org`** (or `public_repo` for public repositories only).
3. Click **Generate token** and save the `ghp_...` token securely (shown only once).

---

## Task 1: Set Up Your Environment & Vertex AI Search Datastore

### 1.1 Clone Repository, Authenticate & Install Tooling

Open **Google Cloud Shell** (or any Linux/macOS terminal) and run:

```bash
# 1. Clone the repository
git clone https://github.com/kenilkb/FDE-build-enterprise-agent.git ~/agents
cd ~/agents

# 2. Configure project & region (persisted in ~/.bashrc for future shell tabs)
export PROJECT_ID="YOUR_GCP_PROJECT_ID"
export REGION="us-central1"
export PATH="${HOME}/.local/bin:${PATH}"

echo "export PROJECT_ID='${PROJECT_ID}'" >> ~/.bashrc
echo "export REGION='${REGION}'" >> ~/.bashrc
echo 'export PATH="${HOME}/.local/bin:${PATH}"' >> ~/.bashrc

# 3. Authenticate BOTH gcloud CLI and Application Default Credentials (ADC)
gcloud auth login
gcloud auth application-default login
gcloud config set project "${PROJECT_ID}"
```

> **Why BOTH `gcloud auth login` and `gcloud auth application-default login`?**
> `gcloud auth login` authenticates CLI commands, whereas `agents-cli deploy` and Python SDKs (`vertexai`, `bigquery`, `google-auth`) read **ADC**. Missing ADC causes deploys to fail with `service account info is missing 'email' field`.

Install `uv`, `agents-cli`, `terraform`, and `kubectl`:

```bash
# Install uv if missing
command -v uv >/dev/null 2>&1 || (curl -LsSf https://astral.sh/uv/install.sh | sh)

# Install Google Agents CLI and coding-agent skills
uv tool install google-agents-cli
agents-cli info
agents-cli setup --agent all

# Install Terraform and kubectl + GKE auth plugin (Debian/Ubuntu/Cloud Shell)
if ! command -v terraform >/dev/null 2>&1; then
  wget -O - https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(grep -oP '(?<=UBUNTU_CODENAME=).*' /etc/os-release || lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/hashicorp.list
  sudo apt-get update && sudo apt-get install -y terraform
fi
sudo apt-get install -y kubectl google-cloud-cli-gke-gcloud-auth-plugin
```

Enable all required Google Cloud APIs:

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

### 1.2 Run the Offline Unit Test Suite (Verify All 5 Agents = 58/58 Passing)

```bash
cd ~/agents
for agent in code-assistant github-agent stackexchange-agent bq-agent salesforce-agent; do
  echo "=== Testing ${agent} ==="
  (cd "${agent}" && uv run pytest tests/unit)
done
```

### 1.3 Create the Vertex AI Search Datastore (`code-manuals-datastore`) & Import PDFs

```bash
# Create datastore
curl -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  -H "X-Goog-User-Project: ${PROJECT_ID}" \
  "https://discoveryengine.googleapis.com/v1/projects/${PROJECT_ID}/locations/global/collections/default_collection/dataStores?dataStoreId=code-manuals-datastore" \
  -d '{"displayName":"Code manuals","industryVertical":"GENERIC","solutionTypes":["SOLUTION_TYPE_SEARCH"],"contentConfig":"CONTENT_REQUIRED"}'

# Wait ~10s for provisioning, then import PDF manuals from Cloud Storage
sleep 10
curl -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  -H "X-Goog-User-Project: ${PROJECT_ID}" \
  "https://discoveryengine.googleapis.com/v1/projects/${PROJECT_ID}/locations/global/collections/default_collection/dataStores/code-manuals-datastore/branches/0/documents:import" \
  -d '{"reconciliationMode":"INCREMENTAL","gcsSource":{"inputUris":["gs://'"${PROJECT_ID}"'-bucket/code_manuals/*"],"dataSchema":"content"}}'
```

> Ingestion runs asynchronously in the background (a few minutes); you can immediately continue to Task 2.

---

## Task 2: Deploy `github-agent` (ADK + GitHub MCP on Vertex AI Agent Runtime)

`github-agent/app/agent.py` connects to the hosted GitHub Copilot MCP endpoint (`https://api.githubcopilot.com/mcp/`) via `McpToolset` with a strict read-only `tool_filter=["search_repositories", "search_issues", "list_issues"]`.

### 2.1 Configure `github-agent/.env`

Replace `PASTE_YOUR_GITHUB_PAT` with your real GitHub token:

```bash
cd ~/agents/github-agent
cat << EOF > .env
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
GOOGLE_GENAI_USE_VERTEXAI=True
MODEL=gemini-3.5-flash
GITHUB_PERSONAL_ACCESS_TOKEN=PASTE_YOUR_GITHUB_PAT
GITHUB_MCP_URL=https://api.githubcopilot.com/mcp/
EOF
```

### 2.2 Deploy to Agent Runtime & Verify Authenticated Card

```bash
cd ~/agents/github-agent
agents-cli deploy --project "${PROJECT_ID}" --no-confirm-project --no-wait \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"

# Poll every ~60s until "✅ Deployment successful!" (~5-8 min)
agents-cli deploy --status --project "${PROJECT_ID}" --no-confirm-project
```

Record the printed **Agent Card URL** and verify both the card and a live query:

```bash
export GITHUB_AGENT_URL="PASTE_PRINTED_GITHUB_AGENT_CARD_URL_HERE"
echo "export GITHUB_AGENT_URL='${GITHUB_AGENT_URL}'" >> ~/.bashrc

# Agent Runtime requires an OAuth2 Bearer token (plain curl returns 401 — expected!)
curl -sS -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "${GITHUB_AGENT_URL}" | python3 -m json.tool

# Run a live ADK query against the deployed Agent Runtime engine
export GITHUB_ENGINE_URL=$(echo "${GITHUB_AGENT_URL}" | sed -E 's#/reasoningEngines/v1/#/v1/#; s#/api/.*##')
agents-cli run --url "${GITHUB_ENGINE_URL}" --mode adk "Find the google/adk-python repository"
```

---

## Task 3: Deploy `stackexchange-agent` (LangGraph + `a2a-sdk` 1.x on Cloud Run)

`stackexchange-agent` demonstrates **framework heterogeneity over A2A**: a deterministic single-node LangGraph `StateGraph` (`START -> search -> END`, no LLM) self-served via `a2a-sdk` 1.x advertising **both** `1.0` and `0.3` JSON-RPC interfaces (`enable_v0_3_compat=True`) so ADK's `0.3.x` client parses its card cleanly.

![A2A Protocol Interoperability & Cross-Runtime Authentication](images/02-a2a-auth-runtimes.png)

### 3.1 Build Image & Deploy Public Cloud Run Service

```bash
cd ~/agents/stackexchange-agent

# Ensure Artifact Registry Docker repo exists
gcloud artifacts repositories describe agents --location="${REGION}" --project="${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud artifacts repositories create agents \
    --repository-format=docker \
    --location="${REGION}" \
    --project="${PROJECT_ID}"

# Build & push container image via Cloud Build
gcloud builds submit \
  --tag "${REGION}-docker.pkg.dev/${PROJECT_ID}/agents/stackexchange-agent:latest" \
  --project="${PROJECT_ID}" \
  ~/agents/stackexchange-agent

# Deploy to Cloud Run
gcloud run deploy stackexchange-agent \
  --image "${REGION}-docker.pkg.dev/${PROJECT_ID}/agents/stackexchange-agent:latest" \
  --region "${REGION}" \
  --project "${PROJECT_ID}" \
  --allow-unauthenticated \
  --port 8080

# Advertise the live HTTPS URL inside the A2A agent card via PUBLIC_URL
export SE_URL=$(gcloud run services describe stackexchange-agent \
  --region "${REGION}" --project "${PROJECT_ID}" --format='value(status.url)')
gcloud run services update stackexchange-agent \
  --region "${REGION}" \
  --project "${PROJECT_ID}" \
  --set-env-vars "PUBLIC_URL=${SE_URL}"
```

### 3.2 Export & Verify `STACKEXCHANGE_AGENT_URL`

```bash
export STACKEXCHANGE_AGENT_URL="${SE_URL}/.well-known/agent-card.json"
echo "export STACKEXCHANGE_AGENT_URL='${STACKEXCHANGE_AGENT_URL}'" >> ~/.bashrc
curl -sS "${STACKEXCHANGE_AGENT_URL}" | python3 -m json.tool
```

Confirm `"supportedInterfaces"` lists both `"1.0"` and `"0.3"` and top-level `"url"` points to `${SE_URL}/a2a/jsonrpc`.

---

## Task 4: Deploy `bq-agent` (BigQuery Vector Search on GKE Autopilot)

`bq-agent` was generated using the **Antigravity coding agent** from a structured product spec (preserved in [`bq-agent/.agents-cli-spec.md`](../bq-agent/.agents-cli-spec.md)). Its `find_similar_bugs(query)` tool embeds queries with `text-embedding-004` (768-dim, `us-central1`) and executes read-only BigQuery `VECTOR_SEARCH(..., distance_type => 'COSINE', top_k => 3)` over `code_assist_bugs.known_bugs`.

### 4.1 Configure `bq-agent/.env` & Terraform Project ID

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

### 4.2 Deploy to GKE Autopilot & Grant Workload Identity IAM Roles

```bash
cd ~/agents/bq-agent
# Provisions VPC, Cloud NAT, GKE Autopilot cluster (~8-10 min), Artifact Registry, Workload Identity, HPA & LoadBalancer
agents-cli deploy --project "${PROJECT_ID}" --region "${REGION}" --no-confirm-project
```

> **Note:** If Terraform returns a transient `Unauthorized` error on `kubernetes_namespace_v1.app` right after creating the cluster, simply re-run `agents-cli deploy` — the cluster credentials resolve cleanly on retry.

Grant read-only BigQuery & Vertex AI embedding permissions to the Workload Identity GSA (`bq-agent-app`):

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

### 4.3 Export & Verify `BQ_AGENT_URL`

```bash
gcloud container clusters get-credentials bq-agent --region="${REGION}" --project="${PROJECT_ID}"
export BQ_EXTERNAL_IP=$(kubectl get svc bq-agent -n bq-agent -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
export BQ_AGENT_URL="http://${BQ_EXTERNAL_IP}:8080/a2a/app/.well-known/agent-card.json"
echo "export BQ_AGENT_URL='${BQ_AGENT_URL}'" >> ~/.bashrc

curl -sS "${BQ_AGENT_URL}" | python3 -m json.tool
cd ~/agents/bq-agent
agents-cli run --url "http://${BQ_EXTERNAL_IP}:8080" --mode a2a \
  "Have we seen a memory leak in a background worker before?"
```

---

## Task 5: Configure Root `code-assistant` Workflow & Publish Skill

All code in `code-assistant/` is already implemented and tested:
- [`app/auth.py`](../code-assistant/app/auth.py): `GoogleADCAuth` attaches auto-refreshing ADC OAuth2 Bearer tokens to `github_agent`.
- [`app/callbacks.py`](../code-assistant/app/callbacks.py): `capture_response_to_state(state_key)` saves each `RemoteA2aAgent`'s final text reply into `session.state`.
- [`app/agent.py`](../code-assistant/app/agent.py): ADK 2.0 `Workflow` wiring `START -> query_extractor -> (github_agent, stackexchange_agent, salesforce_agent, bug_db_agent, manual_search_agent) -> merge (JoinNode) -> synthesizer`.

### 5.1 Publish the `using-developer-knowledge-mcp` Skill to GCP Skill Registry

```bash
cd ~/agents/code-assistant
uv run python scripts/publish_skill.py \
  --project "${PROJECT_ID}" \
  --location "${REGION}"
```

### 5.2 Create `code-assistant/.env` & Test Locally in Playground

*(If you haven't deployed `salesforce-agent` yet, keep `SALESFORCE_AGENT_URL=added-in-task-7` temporarily and update it in Task 7; or complete Task 7 first to deploy all 4 specialists in one pass.)*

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
SALESFORCE_AGENT_URL=${SALESFORCE_AGENT_URL:-added-in-task-7}
BQ_AGENT_URL=${BQ_AGENT_URL}
EOF

# Verify none of the specialist URLs are blank
grep -E '_AGENT_URL=' .env

# Optional local interactive test
agents-cli install
agents-cli playground
```

---

## Task 6: Deploy Root `code-assistant` & Register in Gemini Enterprise

### 6.1 Deploy to Agent Runtime

> **Why `rm -rf .venv` before deploying?** Local testing creates `.venv/bin/python` symlinks outside the project root that the Agent Runtime source packager rejects. Agent Runtime rebuilds dependencies cleanly from `pyproject.toml` and `uv.lock`.

```bash
cd ~/agents/code-assistant
rm -rf .venv
agents-cli deploy --project "${PROJECT_ID}" --no-confirm-project --no-wait \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"

# Poll until "✅ Deployment successful!"
agents-cli deploy --status --project "${PROJECT_ID}" --no-confirm-project
```

### 6.2 Provision & Authorize the Agent Runtime Service Account

Locally, `code-assistant` uses your user credentials. On Agent Runtime, it runs as `service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com` and needs two explicit IAM roles (otherwise calls to `github-agent`, Skill Registry, or `code-manuals-datastore` return `403 PERMISSION_DENIED`):

```bash
gcloud beta services identity create --service=aiplatform.googleapis.com --project="${PROJECT_ID}"
export PROJECT_NUMBER=$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --role="roles/aiplatform.user"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --role="roles/discoveryengine.viewer"
```

### 6.3 Create Gemini Enterprise App & Configure Authentication (Console UI)

> **Important:** Always create the Gemini Enterprise app via the Console UI (not REST API) so the platform initializes agent creation quota.

1. In the Google Cloud Console, search **Gemini Enterprise** -> accept terms -> click **Create app**.
2. Set **App Name** to `enterprise-app`, click **Edit** next to App ID and set it to `enterprise-app`, choose **Location: `global`**, and click **Create**.
3. Go to **Settings -> Authentication** -> click **Edit** for `global` -> select **Google Identity** -> **Save**.

### 6.4 Publish `Code Assist` to Gemini Enterprise & Grant User Access

```bash
cd ~/agents/code-assistant
agents-cli publish gemini-enterprise \
  --gemini-enterprise-app-id "projects/${PROJECT_NUMBER}/locations/global/collections/default_collection/engines/enterprise-app" \
  --display-name "Code Assist" \
  --description "Researches a production error across a bug database, the engineering handbook, Salesforce, GitHub, and Stack Exchange, and returns one cited fix."
```

1. In Gemini Enterprise, open **`enterprise-app` -> Agents -> Code Assist -> User permissions** -> **Add user** -> add your user (or **All users**) with role **Agent User** -> **Save**.
2. Open **Integration** -> click **The link to your web app** -> select **Code Assist** and test:
   > `A CloudSQL connection fails with "too many connections" under load. Have we hit this incident before, what does the engineering handbook recommend, and what are the known fixes?`

---

## Task 7: Extend the System with `salesforce-agent` (External Client App + Cloud Run)

### 7.1 Create the Salesforce External Client App (2-Legged OAuth)

1. In your Salesforce Developer Org, open **Setup (⚙️)** -> search **App Manager** -> click **New External Client App**.
2. Name: `L400 Lab`, Contact Email: your email.
3. Under **API (Enable OAuth Settings)**:
   - Check **Enable OAuth**.
   - Callback URL: `https://login.salesforce.com/services/oauth2/callback`.
   - Selected OAuth Scopes: **Manage user data via APIs (`api`)** and **Perform requests at any time (`refresh_token`, `offline_access`)**.
   - Under **Flow Enablement**: check **Enable Client Credentials Flow**.
   - Click **Create**.
4. In Setup Quick Find, open **External Client App Manager** -> dropdown on **L400 Lab** -> **Edit Policies**:
   - Expand **OAuth Policies -> OAuth Flows and External Client App Enhancements**.
   - Check **Enable Client Credentials Flow**.
   - Set **Run-As User** to your Salesforce username (from Setup -> *Personal Information*).
   - Set **IP Relaxation** to **Relax IP restrictions**.
   - Click **Save**.
5. Open **L400 Lab -> Settings -> OAuth Settings -> Consumer Key and Secret** (verify via emailed code) and copy:
   - **Consumer Key** -> `SALESFORCE_CLIENT_ID`
   - **Consumer Secret** -> `SALESFORCE_CLIENT_SECRET`
6. In Setup Quick Find, open **My Domain** -> copy the bare host from **Current My Domain URL** (e.g., `myorg-dev-ed.develop.my.salesforce.com`, no `https://`) -> `SALESFORCE_DOMAIN`.

### 7.2 Configure & Deploy `salesforce-agent` to Cloud Run

```bash
cd ~/agents/salesforce-agent
cat << EOF > .env
GOOGLE_CLOUD_PROJECT=${PROJECT_ID}
GOOGLE_CLOUD_LOCATION=global
GOOGLE_GENAI_USE_VERTEXAI=True
MODEL=gemini-3.5-flash
SALESFORCE_DOMAIN=PASTE_MY_DOMAIN_HOST
SALESFORCE_CLIENT_ID=PASTE_CONSUMER_KEY
SALESFORCE_CLIENT_SECRET=PASTE_CONSUMER_SECRET
EOF

agents-cli deploy --project "${PROJECT_ID}" --region "${REGION}" --no-confirm-project \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"

# Grant public invoker so code-assistant can reach salesforce-agent over A2A
gcloud run services add-iam-policy-binding salesforce-agent \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --member="allUsers" \
  --role="roles/run.invoker"

# Export URL and test directly
export SF_URL=$(gcloud run services describe salesforce-agent --region "${REGION}" --project "${PROJECT_ID}" --format='value(status.url)')
export SALESFORCE_AGENT_URL="${SF_URL}/a2a/app/.well-known/agent-card.json"
echo "export SALESFORCE_AGENT_URL='${SALESFORCE_AGENT_URL}'" >> ~/.bashrc

curl -sS "${SALESFORCE_AGENT_URL}" | python3 -m json.tool
agents-cli run --url "${SF_URL}" --mode a2a "ADR-007"
```

---

## Task 8: Add Per-User Long-Term Memory with Vertex AI Memory Bank

![Per-User Long-Term Memory Across Stateless A2A Conversations](images/03-memory-bank-flow.png)

### 8.1 Provision the Regional Vertex AI Memory Bank (Idempotent)

> **Critical Rules:**
> 1. Always pass `GOOGLE_CLOUD_PROJECT` and `MEMORY_BANK_LOCATION` **inline with `\`** (or via `export`) so `uv run` inherits them!
> 2. Keep `MEMORY_BANK_LOCATION=us-central1` even though `GOOGLE_CLOUD_LOCATION=global` — the global endpoint does not serve Memory Bank (`404`).

```bash
cd ~/agents/salesforce-agent

GOOGLE_CLOUD_PROJECT="${PROJECT_ID}" \
MEMORY_BANK_LOCATION="us-central1" \
uv run python scripts/create_memory_bank.py
```

Copy the printed numeric `MEMORY_BANK_ID` (e.g., `1234567890`) and append both lines to `~/agents/salesforce-agent/.env`:

```bash
export MEMORY_BANK_ID="PASTE_NUMERIC_MEMORY_BANK_ID"
cat << EOF >> ~/agents/salesforce-agent/.env
MEMORY_BANK_ID=${MEMORY_BANK_ID}
MEMORY_BANK_LOCATION=us-central1
EOF
```

### 8.2 Redeploy `salesforce-agent` (with Memory Bank) & `code-assistant` (with `SALESFORCE_AGENT_URL` + `user_id_meta_provider`)

```bash
# 1. Redeploy salesforce-agent & re-apply public invoker (deploy resets Cloud Run IAM!)
cd ~/agents/salesforce-agent
agents-cli deploy --project "${PROJECT_ID}" --region "${REGION}" --no-confirm-project \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"

gcloud run services add-iam-policy-binding salesforce-agent \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --member="allUsers" \
  --role="roles/run.invoker"

# 2. Ensure code-assistant/.env has the live SALESFORCE_AGENT_URL, then redeploy root
sed -i "s|^SALESFORCE_AGENT_URL=.*|SALESFORCE_AGENT_URL=${SALESFORCE_AGENT_URL}|" ~/agents/code-assistant/.env

cd ~/agents/code-assistant
rm -rf .venv
agents-cli deploy --project "${PROJECT_ID}" --no-confirm-project --no-wait \
  --update-env-vars "$(grep -v '^#' .env | grep -v '^$' | grep -v '^GOOGLE_CLOUD_PROJECT' | paste -sd,)"

agents-cli deploy --status --project "${PROJECT_ID}" --no-confirm-project
```

### 8.3 Verify Cross-Conversation Per-User Recall

1. **In Gemini Enterprise (`Code Assist`):**
   - **Conversation 1:** State a durable fact about yourself:
     > `I'm on the Payments team and I only care about Spanner documents.`
   - Wait **~60 seconds** for Memory Bank's asynchronous extraction.
   - **Conversation 2 (New Chat):** Ask a follow-up without repeating your team or database preference, and confirm `Code Assist` personalizes its Salesforce search and answer to **Payments / Spanner**.
2. **Inspect Stored Memories in Google Cloud Console:**
   - Open: `https://console.cloud.google.com/agent-platform/runtimes/locations/us-central1/agent-engines/<MEMORY_BANK_ID>/memories?project=<PROJECT_ID>`
   - Verify the extracted memory appears under your logged-in user email.
3. **Optional CLI Recall Check (`user_id="cli-user"`):**
   ```bash
   cd ~/agents/salesforce-agent
   agents-cli run "I'm on the Payments team and I only care about Spanner documents."
   sleep 60
   agents-cli run "What team am I on and which documents do I care about?"
   ```

---

## Troubleshooting & Common Gotchas

| Symptom / Error | Root Cause | Exact Fix |
| :--- | :--- | :--- |
| `SystemExit: Set GOOGLE_CLOUD_PROJECT.` running `create_memory_bank.py` | Assigning `GOOGLE_CLOUD_PROJECT=...` on a separate line without `export` or `\` keeps it shell-local. | Use `export` or inline `\` continuations on the `uv run` command. |
| `404 Not Found` on Memory Bank `memories` | `MEMORY_BANK_LOCATION` set to `global`. | Always keep `MEMORY_BANK_LOCATION=us-central1`. |
| `A deployment operation is already in progress` | Prior `--no-wait` deploy completed on GCP, leaving `pending_operation` in `deployment_metadata.json`. | Run `agents-cli deploy --status` once to finalize metadata, then retry deploy. |
| `403 Forbidden` calling `salesforce-agent` after redeploy | `agents-cli deploy` resets Cloud Run IAM bindings. | Re-run `gcloud run services add-iam-policy-binding salesforce-agent --region=${REGION} --member=allUsers --role=roles/run.invoker`. |
| `401 UNAUTHENTICATED` curling `GITHUB_AGENT_URL` | Agent Runtime endpoints require OAuth2 Bearer tokens. | Pass `-H "Authorization: Bearer $(gcloud auth print-access-token)"`. |
| `403 PERMISSION_DENIED` from root calling GitHub or Datastore | Runtime SA missing IAM grants or IAM still propagating. | Grant `roles/aiplatform.user` and `roles/discoveryengine.viewer` to `service-${PROJECT_NUMBER}@gcp-sa-aiplatform-re.iam.gserviceaccount.com` and wait 1–2 min. |
| `service account info is missing 'email' field` | Local ADC token expired. | Run `gcloud auth application-default login` (and `gcloud auth login`). |
| Salesforce SOSL returns `[]` right after uploading files | Salesforce asynchronous file indexing lags ~15 minutes. | Verify Run-As user has *Query All Files* + *Relax IP restrictions* and wait ~15 minutes. |
| `bq-agent` fails BigQuery query on GKE | `bq-agent-app` GSA missing read-only BigQuery roles or Workload Identity binding. | Grant `roles/bigquery.jobUser`, `roles/bigquery.dataViewer`, and `roles/aiplatform.user` to `bq-agent-app@${PROJECT_ID}.iam.gserviceaccount.com`. |

---

## Appendix A: Bootstrapping Data Assets on a Brand-New Non-Lab GCP Project

1. **GCS Manuals Bucket:**
   ```bash
   gcloud storage buckets create "gs://${PROJECT_ID}-bucket" --location="${REGION}" --project="${PROJECT_ID}"
   gcloud storage cp /path/to/your/runbooks/*.pdf "gs://${PROJECT_ID}-bucket/code_manuals/"
   ```
2. **BigQuery `code_assist_bugs.known_bugs` Table (`us-central1`):**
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
   Embed each incident `description` using **`text-embedding-004`** (768 dimensions) in `us-central1`.
