"""Prompt templates: document extraction and the analysis narrative.

PROMPT_VERSION identifies the prompt set. Bump it whenever any prompt text or
output schema changes: it is part of every analysis' config hash, so cached or
idempotent results produced with older prompts are never returned.
"""

PROMPT_VERSION = "p2.0.0"  # p2: adds the analysis narrative prompt
