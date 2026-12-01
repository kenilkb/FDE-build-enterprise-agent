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

"""Shared pytest configuration ensuring config env defaults exist in clean test runs."""

import os

import dotenv

dotenv.load_dotenv()
os.environ.setdefault("MODEL", "gemini-3.5-flash")
os.environ.setdefault("BQ_DATASET", "code_assist_bugs")
os.environ.setdefault("BQ_TABLE", "known_bugs")
os.environ.setdefault("BQ_LOCATION", "us-central1")
os.environ.setdefault("EMBEDDING_MODEL", "text-embedding-004")
