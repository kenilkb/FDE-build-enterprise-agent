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

"""Read-only BigQuery semantic vector search tool over past engineering incidents."""

from __future__ import annotations

import logging
import os
import re

import google.auth
from dotenv import load_dotenv
from google import genai
from google.cloud import bigquery
from google.genai import types

load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_BQ_DATASET = "code_assist_bugs"
DEFAULT_BQ_TABLE = "known_bugs"
DEFAULT_BQ_LOCATION = "us-central1"
DEFAULT_EMBEDDING_MODEL = "text-embedding-004"
TOP_K = 3

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_-]+$")

_embed_clients: dict[tuple[str, str], genai.Client] = {}
_bq_clients: dict[tuple[str, str], bigquery.Client] = {}


def _resolve_project_id() -> str:
    """Resolve the GCP project ID from env or Application Default Credentials."""
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
    if project_id:
        return project_id
    _, detected_project = google.auth.default()
    if not detected_project:
        raise RuntimeError(
            "GOOGLE_CLOUD_PROJECT is not set and could not be determined from ADC."
        )
    return detected_project


def _validate_identifier(value: str, name: str) -> str:
    """Validate BigQuery project/dataset/table identifiers before formatting SQL."""
    if not _IDENTIFIER_RE.match(value):
        raise ValueError(f"Invalid BigQuery {name} identifier: {value!r}")
    return value


def _get_embed_client(project_id: str, location: str) -> genai.Client:
    """Return a cached Vertex AI GenAI client pinned to the table's region."""
    key = (project_id, location)
    client = _embed_clients.get(key)
    if client is None:
        client = genai.Client(
            vertexai=True,
            project=project_id,
            location=location,
        )
        _embed_clients[key] = client
    return client


def _get_bq_client(project_id: str, location: str) -> bigquery.Client:
    """Return a cached read-only-usage BigQuery client in the table's region."""
    key = (project_id, location)
    client = _bq_clients.get(key)
    if client is None:
        client = bigquery.Client(project=project_id, location=location)
        _bq_clients[key] = client
    return client


def _embed_query(
    query: str,
    *,
    project_id: str,
    location: str,
    embedding_model: str,
) -> list[float]:
    """Embed the search query with ``text-embedding-004`` in the table's region."""
    client = _get_embed_client(project_id, location)
    response = client.models.embed_content(
        model=embedding_model,
        contents=query,
        config=types.EmbedContentConfig(task_type="RETRIEVAL_QUERY"),
    )
    if not response.embeddings or not response.embeddings[0].values:
        raise RuntimeError("Embedding API returned an empty embedding vector.")
    return [float(v) for v in response.embeddings[0].values]


def _query_similar_bugs(
    query_vector: list[float],
    *,
    project_id: str,
    dataset: str,
    table: str,
    location: str,
) -> list[dict[str, object]]:
    """Run read-only BigQuery VECTOR_SEARCH (COSINE, top_k=3) ordered by distance."""
    safe_project = _validate_identifier(project_id, "project")
    safe_dataset = _validate_identifier(dataset, "dataset")
    safe_table = _validate_identifier(table, "table")

    sql = f"""
SELECT
  base.bug_id AS bug_id,
  base.title AS title,
  base.description AS description,
  base.resolution AS resolution,
  distance
FROM VECTOR_SEARCH(
  TABLE `{safe_project}.{safe_dataset}.{safe_table}`,
  'description_embedding',
  (SELECT @query_embedding AS embedding),
  query_column_to_search => 'embedding',
  top_k => {TOP_K},
  distance_type => 'COSINE'
)
ORDER BY distance ASC
"""
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ArrayQueryParameter(
                "query_embedding",
                "FLOAT64",
                query_vector,
            )
        ]
    )
    client = _get_bq_client(project_id, location)
    rows = client.query(sql, job_config=job_config, location=location).result()
    return [
        {
            "bug_id": row["bug_id"],
            "title": row["title"],
            "description": row["description"],
            "resolution": row["resolution"],
            "distance": float(row["distance"]),
        }
        for row in rows
    ]


def find_similar_bugs(query: str) -> str:
    """Search the internal BigQuery bug database for similar past engineering incidents.

    Embeds the free-text problem description and runs semantic vector search
    (cosine distance, top 3) over ``code_assist_bugs.known_bugs`` to retrieve
    matching historical bugs and their concrete resolutions.

    Args:
        query: Free-text software problem description (exception, key stack-trace
            terms, language/framework, and observed symptom).

    Returns:
        Formatted matches containing ``bug_id``, ``title``, ``description``,
        ``resolution``, and cosine ``distance``, ``"No similar bugs found."``
        when nothing is returned, or a graceful degradation message if the
        embedding service or BigQuery is temporarily unavailable.
    """
    cleaned_query = query.strip()
    if not cleaned_query:
        return "No similar bugs found."

    dataset = os.environ.get("BQ_DATASET", DEFAULT_BQ_DATASET).strip()
    table = os.environ.get("BQ_TABLE", DEFAULT_BQ_TABLE).strip()
    location = os.environ.get("BQ_LOCATION", DEFAULT_BQ_LOCATION).strip()
    embedding_model = os.environ.get("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL).strip()

    try:
        project_id = _resolve_project_id()
    except Exception as exc:
        logger.warning("Could not resolve GCP project for bug search: %s", exc)
        return (
            "Bug database search is temporarily unavailable: GCP project "
            f"credentials could not be resolved ({exc})."
        )

    try:
        query_vector = _embed_query(
            cleaned_query,
            project_id=project_id,
            location=location,
            embedding_model=embedding_model,
        )
    except Exception as exc:
        logger.warning("Query embedding failed in find_similar_bugs: %s", exc)
        return (
            "Bug database search is temporarily unavailable: could not generate "
            f"query embedding with {embedding_model} in {location} ({exc})."
        )

    try:
        matches = _query_similar_bugs(
            query_vector,
            project_id=project_id,
            dataset=dataset,
            table=table,
            location=location,
        )
    except Exception as exc:
        logger.warning("BigQuery VECTOR_SEARCH failed in find_similar_bugs: %s", exc)
        return (
            "Bug database search is temporarily unavailable: BigQuery query "
            f"failed ({exc})."
        )

    if not matches:
        return "No similar bugs found."

    lines = [
        f"Top {len(matches)} candidate incident(s) from BigQuery "
        "(ordered by ascending cosine distance):"
    ]
    for idx, match in enumerate(matches, start=1):
        lines.append(
            f"\n[{idx}] bug_id: {match['bug_id']}\n"
            f"title: {match['title']}\n"
            f"cosine_distance: {match['distance']:.4f}\n"
            f"description: {match['description']}\n"
            f"resolution: {match['resolution']}"
        )
    return "\n".join(lines)
