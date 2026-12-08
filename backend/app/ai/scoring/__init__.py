"""Deterministic scoring engine.

SCORING_VERSION identifies the scoring algorithm, weights and skill taxonomy.
Bump it whenever scoring logic, weights or taxonomy.yaml change; it is part of
every analysis' config hash, so old results are never reused under new rules.
"""

SCORING_VERSION = "s1.0.0"
