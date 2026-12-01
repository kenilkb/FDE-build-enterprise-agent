# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Unit tests for find_similar_bugs, config loading, and A2A single-skill card."""

from __future__ import annotations

import importlib
import inspect
from types import SimpleNamespace
from typing import Any

import pytest
from a2a.server.tasks import InMemoryTaskStore
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.cloud import bigquery

from app import tools
from app.app_utils.a2a import attach_a2a_routes


def test_find_similar_bugs_signature() -> None:
    """Verify exact tool signature: find_similar_bugs(query: str) -> str."""
    sig = inspect.signature(tools.find_similar_bugs)
    params = list(sig.parameters.values())
    assert len(params) == 1
    assert params[0].name == "query"
    assert params[0].default is inspect.Parameter.empty
    hints = inspect.get_annotations(tools.find_similar_bugs, eval_str=True)
    assert hints["query"] is str
    assert hints["return"] is str


def test_find_similar_bugs_blank_query_returns_not_found() -> None:
    """Blank queries return 'No similar bugs found.' without calling external APIs."""
    result = tools.find_similar_bugs("   ")
    assert "no similar bugs found" in result.lower()


def test_find_similar_bugs_embeds_and_queries_vector_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify embedding model/region, VECTOR_SEARCH SQL, FLOAT64 param, and output fields."""
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")
    monkeypatch.setenv("BQ_DATASET", "code_assist_bugs")
    monkeypatch.setenv("BQ_TABLE", "known_bugs")
    monkeypatch.setenv("BQ_LOCATION", "us-central1")
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-004")

    recorded: dict[str, Any] = {}

    class FakeModels:
        def embed_content(self, *, model: str, contents: str, config: Any) -> Any:
            recorded["embed_model"] = model
            recorded["embed_contents"] = contents
            recorded["embed_config"] = config
            return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.25] * 768)])

    fake_embed_client = SimpleNamespace(models=FakeModels())

    def fake_get_embed_client(project_id: str, location: str) -> Any:
        recorded["embed_project"] = project_id
        recorded["embed_location"] = location
        return fake_embed_client

    sample_rows = [
        {
            "bug_id": "BUG-1001",
            "title": "FastAPI service returns 500 on startup after dependency bump",
            "description": "PydanticUserError on startup after upgrading to Pydantic v2.",
            "resolution": "Migrate models to ConfigDict and call model_rebuild().",
            "distance": 0.1359,
        }
    ]

    class FakeQueryJob:
        def result(self) -> list[dict[str, Any]]:
            return sample_rows

    class FakeBQClient:
        def query(
            self,
            sql: str,
            *,
            job_config: bigquery.QueryJobConfig,
            location: str,
        ) -> FakeQueryJob:
            recorded["sql"] = sql
            recorded["job_config"] = job_config
            recorded["bq_query_location"] = location
            return FakeQueryJob()

    def fake_get_bq_client(project_id: str, location: str) -> Any:
        recorded["bq_project"] = project_id
        recorded["bq_location"] = location
        return FakeBQClient()

    monkeypatch.setattr(tools, "_get_embed_client", fake_get_embed_client)
    monkeypatch.setattr(tools, "_get_bq_client", fake_get_bq_client)

    output = tools.find_similar_bugs(
        "FastAPI returns a 500 on startup after a dependency bump."
    )

    # Embedding compatibility checks
    assert recorded["embed_project"] == "test-proj"
    assert recorded["embed_location"] == "us-central1"
    assert recorded["embed_model"] == "text-embedding-004"

    # BigQuery VECTOR_SEARCH checks (read-only SELECT, COSINE, top_k => 3, FLOAT64 array)
    sql = recorded["sql"]
    assert "VECTOR_SEARCH" in sql
    assert "`test-proj.code_assist_bugs.known_bugs`" in sql
    assert "'description_embedding'" in sql
    assert "top_k => 3" in sql
    assert "distance_type => 'COSINE'" in sql
    assert "ORDER BY distance ASC" in sql
    for forbidden in ("INSERT", "UPDATE", "DELETE", "DROP", "CREATE", "MERGE", "ALTER"):
        assert forbidden not in sql.upper()

    params = recorded["job_config"].query_parameters
    assert len(params) == 1
    param = params[0]
    assert isinstance(param, bigquery.ArrayQueryParameter)
    assert param.name == "query_embedding"
    assert param.array_type == "FLOAT64"
    assert len(param.values) == 768
    assert recorded["bq_query_location"] == "us-central1"

    # Output format checks
    assert "BUG-1001" in output
    assert "FastAPI service returns 500 on startup after dependency bump" in output
    assert "PydanticUserError on startup" in output
    assert "Migrate models to ConfigDict" in output
    assert "0.1359" in output


def test_find_similar_bugs_empty_table_returns_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When BigQuery returns zero rows, return 'No similar bugs found.'."""
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")
    monkeypatch.setattr(
        tools,
        "_embed_query",
        lambda query, **kwargs: [0.1] * 768,
    )
    monkeypatch.setattr(tools, "_query_similar_bugs", lambda vec, **kwargs: [])

    output = tools.find_similar_bugs("Some obscure symptom")
    assert "no similar bugs found" in output.lower()


def test_find_similar_bugs_graceful_degradation_on_embed_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When Vertex AI embedding fails, return a degradation string without raising."""
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")

    def boom(*args: Any, **kwargs: Any) -> list[float]:
        raise RuntimeError("503 Service Unavailable")

    monkeypatch.setattr(tools, "_embed_query", boom)

    output = tools.find_similar_bugs("Database timeout")
    assert "temporarily unavailable" in output.lower()


def test_find_similar_bugs_graceful_degradation_on_bigquery_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When BigQuery fails, return a degradation string without raising."""
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")
    monkeypatch.setattr(tools, "_embed_query", lambda *a, **kw: [0.1] * 768)

    def bq_boom(*args: Any, **kwargs: Any) -> list[dict[str, object]]:
        raise RuntimeError("BigQuery backend error")

    monkeypatch.setattr(tools, "_query_similar_bugs", bq_boom)

    output = tools.find_similar_bugs("Database timeout")
    assert "temporarily unavailable" in output.lower()


def test_agent_reads_model_from_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify app.agent reads MODEL dynamically from environment config."""
    import app.agent as agent_module

    monkeypatch.setenv("MODEL", "custom-test-model-id")
    reloaded = importlib.reload(agent_module)
    try:
        assert reloaded.MODEL == "custom-test-model-id"
        assert reloaded.root_agent.model.model == "custom-test-model-id"
        assert tools.find_similar_bugs in reloaded.root_agent.tools
    finally:
        monkeypatch.setenv("MODEL", "gemini-3.5-flash")
        importlib.reload(agent_module)


@pytest.mark.asyncio
async def test_a2a_card_single_skill_and_public_url() -> None:
    """Verify A2A agent card exposes a single skill, example query, and public URL."""
    from app.agent import app as adk_app
    from app.agent import root_agent

    fastapi_app = FastAPI()
    runner = Runner(
        app=adk_app,
        session_service=InMemorySessionService(),
        auto_create_session=True,
    )
    public_base = "http://203.0.113.42:8080"
    await attach_a2a_routes(
        fastapi_app,
        agent=root_agent,
        runner=runner,
        task_store=InMemoryTaskStore(),
        rpc_path="/a2a/app",
        app_url=public_base,
    )

    client = TestClient(fastapi_app)
    for path in (
        "/a2a/app/.well-known/agent-card.json",
        "/.well-known/agent-card.json",
    ):
        resp = client.get(path)
        assert resp.status_code == 200
        card = resp.json()

        # Single focused skill with representative example query
        skills = card.get("skills", [])
        assert len(skills) == 1
        skill = skills[0]
        assert skill["examples"] == [
            "FastAPI returns a 500 on startup after a dependency bump."
        ]

        # Reachable public address advertised on interfaces
        interfaces = card.get("supportedInterfaces", [])
        assert interfaces
        assert all(iface["url"] == f"{public_base}/a2a/app" for iface in interfaces)
