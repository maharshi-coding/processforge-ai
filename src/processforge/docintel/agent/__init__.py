"""Document-intelligence AI agent.

A bounded, provider-independent agent that plans engineering-document changes
through typed tools over a :class:`DocumentSession`, proposes a change set for
engineer approval, and applies it only on explicit confirmation. Reuses the
process-engineering agent's tool and provider abstractions.
"""

from __future__ import annotations

from .orchestrator import DocAgentConfig, DocumentAgent, DocumentAgentResult
from .session import DocumentSession
from .tools import DocumentTools

__all__ = [
    "DocumentAgent",
    "DocAgentConfig",
    "DocumentAgentResult",
    "DocumentSession",
    "DocumentTools",
]
