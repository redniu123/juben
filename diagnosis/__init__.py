"""Isolated V3 domain for short-video script diagnosis.

This package deliberately has no dependency on Juben's application entry point or
LLM clients, so its schemas and evaluation harness remain usable offline.
"""

from diagnosis.schemas import *  # noqa: F401,F403

__version__ = "0.1.0"
