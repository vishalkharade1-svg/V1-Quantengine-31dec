"""QuantEngine AI Operator: safe, auditable automation over existing services.

The operator plans plain-English objectives into registered-tool
workflows, enforces permission modes server-side, executes against
the existing research/market-data services, verifies outcomes, and
explains results. It has no shell, credential, code-modification, or
live-execution capability by construction.
"""
from core.ai_operator.operator import AIOperator

__all__ = ["AIOperator"]
