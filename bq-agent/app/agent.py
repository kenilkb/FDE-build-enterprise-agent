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

"""Bug Database specialist ADK agent (`bq-agent`).

Performs read-only semantic search over past engineering incidents in BigQuery
(`code_assist_bugs.known_bugs`) and exposes a single A2A skill for peer callers.
"""

import os

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import Gemini
from google.genai import types

from app.tools import find_similar_bugs

load_dotenv()

MODEL = os.environ["MODEL"]

INSTRUCTION = (
    "You are a specialist Bug Database agent that answers one question well: "
    "'Have we seen this software problem before, and how was it fixed?'\n\n"
    "Rules:\n"
    "1. For any reported software error, exception, stack trace, or symptom, "
    "ALWAYS call `find_similar_bugs` with a focused description of the problem "
    "(exception type, key stack-trace tokens, language/framework, and symptom).\n"
    "2. Inspect the candidate incidents returned by `find_similar_bugs`. Note "
    "that vector search always returns the top-k closest rows even for unrelated "
    "queries: check both the problem details and `cosine_distance` before "
    "treating a candidate as a match. Discard candidates that are about a "
    "different technology, error, or root cause.\n"
    "3. When one or more returned incidents genuinely match the reported "
    "problem, provide a concise, practical answer summarizing the matching "
    "incident(s) and their concrete `resolution`, explicitly citing each "
    "`bug_id` (for example, `BUG-1001`).\n"
    "4. Stay strictly grounded in what `find_similar_bugs` returned. NEVER "
    "invent, extrapolate, or fabricate bug IDs, incidents, causes, or fixes.\n"
    "5. If `find_similar_bugs` returns 'No similar bugs found.' or none of the "
    "returned candidates are actually relevant to the reported problem, state "
    "clearly that no similar bugs were found in the internal bug database.\n"
    "6. If `find_similar_bugs` reports that the embedding service or BigQuery "
    "is temporarily unavailable, report that degradation clearly without "
    "guessing at an answer."
)

root_agent = Agent(
    # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml:
    # telemetry reports this name as gen_ai.agent.name, and agents-cli reports the
    # manifest's value.
    name="bq_agent",
    model=Gemini(
        model=MODEL,
        retry_options=types.HttpRetryOptions(attempts=3),
    ),
    description=(
        "Semantic search specialist over the internal BigQuery bug database of "
        "past engineering incidents and their resolutions."
    ),
    instruction=INSTRUCTION,
    generate_content_config=types.GenerateContentConfig(
        temperature=0.0,
    ),
    tools=[find_similar_bugs],
)

app = App(
    root_agent=root_agent,
    name="app",
)
