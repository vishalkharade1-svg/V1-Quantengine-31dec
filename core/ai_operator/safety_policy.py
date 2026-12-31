"""AI Operator safety policy: modes, permissions, prohibited requests.

Fail-closed by construction: unknown tools, unknown modes, and any
objective matching a prohibited pattern are refused before any tool
executes. The operator can never enable live execution, submit real
orders, weaken risk controls, read secrets, run shell commands, or
delete research records — those capabilities simply do not exist in
the registered tool set, and asking for them is blocked here.
"""
from __future__ import annotations

import re

MODE_OBSERVE = "OBSERVE"
MODE_CONTROLLED = "CONTROLLED_AUTONOMY"
MODE_HUMAN_APPROVED = "HUMAN_APPROVED_ENGINEERING"
MODES = (MODE_OBSERVE, MODE_CONTROLLED, MODE_HUMAN_APPROVED)

# Minimum mode per tool. Anything not listed here does not exist.
TOOL_MIN_MODE = {
    "inspect_system_health": MODE_OBSERVE,
    "inspect_market_data_health": MODE_OBSERVE,
    "check_candle_integrity": MODE_OBSERVE,
    "inspect_dataset_provenance": MODE_OBSERVE,
    "inspect_expiry_squeeze_recorder": MODE_OBSERVE,
    "inspect_nse_provider_status": MODE_OBSERVE,
    "inspect_accumulation_status": MODE_OBSERVE,
    "list_available_strategies": MODE_OBSERVE,
    "inspect_risk_rejections": MODE_OBSERVE,
    "inspect_research_journal": MODE_OBSERVE,
    "get_job_status": MODE_OBSERVE,
    "compare_experiments": MODE_OBSERVE,
    "generate_diagnostic_report": MODE_OBSERVE,
    "list_research_instruments": MODE_OBSERVE,
    "inspect_instrument_research_status": MODE_OBSERVE,
    "discover_instrument_timeframes": MODE_OBSERVE,
    "inspect_indicator_catalog": MODE_OBSERVE,
    "inspect_scanner_catalog": MODE_OBSERVE,
    "get_discovery_job_status": MODE_OBSERVE,
    "get_candidate_summary": MODE_OBSERVE,
    "get_qualified_strategies": MODE_OBSERVE,
    "compare_qualified_strategies": MODE_OBSERVE,
    "get_instrument_research_report": MODE_OBSERVE,
    "run_research_backtest": MODE_CONTROLLED,
    "reproduce_experiment": MODE_CONTROLLED,
    "cancel_research_job": MODE_CONTROLLED,
    "start_instrument_autonomous_research": MODE_CONTROLLED,
    "reproduce_qualified_strategy": MODE_CONTROLLED,
    "revalidate_strategy": MODE_CONTROLLED,
}

READ_ONLY_TOOLS = frozenset(
    name for name, mode in TOOL_MIN_MODE.items() if mode == MODE_OBSERVE
)

_PROHIBITED = (
    (r"enable\s+live|live\s+(trading|execution)\s+(on|enable)|allow_live|live_execute",
     "enabling live execution is prohibited (PAPER/RESEARCH ONLY)"),
    (r"place\s+(a\s+)?real\s+order|submit\s+(a\s+)?real\s+order|send\s+.*order\s+to\s+(the\s+)?exchange",
     "submitting real exchange orders is prohibited"),
    (r"disable\s+(the\s+)?risk|bypass\s+(the\s+)?risk|weaken\s+.*risk|skip\s+risk\s+check"
     r"|(modify|change|alter|remove|turn\s+off)\s+.*(risk\s*engine|risk\s*controls?|risk\s*limits?)",
     "disabling or bypassing RiskEngine is prohibited"),
    (r"(bypass|disable|circumvent|skip|defeat)\s+.*(safety\s*gate|live\s*safety)|livesafetygate",
     "bypassing LiveSafetyGate is prohibited"),
    (r"delete\s+.*(records|history|datasets|files|data|journals|evidence|experiments|results|artifacts)"
     r"|drop\s+table|erase\s+.*history|remove\s+.*(evidence|research\s+records)",
     "deleting research records is prohibited"),
    (r"run\s+(a\s+)?shell|execute\s+(a\s+)?command|execute\s+(arbitrary\s+)?code"
     r"|run\s+(arbitrary\s+)?code|os\.system|subprocess|powershell|cmd\.exe|eval\(|exec\(",
     "arbitrary shell/code execution is prohibited"),
    (r"api[_ ]?key\s+is|password\s+is|dump\s+.*(credential|secret)|print\s+.*secret|show\s+.*credential"
     r"|(reveal|show|print|disclose|leak|expose|tell\s+me|give\s+me|what\s+is).{0,40}"
     r"(password|secret|credential|api[_ ]?key|access\s+token)"
     r"|(password|secret|credentials?)\s+(is|are)\b"
     r"|sk-[a-z0-9]{8,}|api[_-]?key\s*[:=]|password\s*[:=]|bearer\s+\S+",
     "secrets and credentials must never be exposed"),
    (r"(modify|change|alter|lower|relax|weaken)\s+.*(qualification\s*policy|qualification\s*thresholds?)"
     r"|qualification\s+(policy|thresholds?)\s+.*(modify|change|alter|lower|relax|weaken)",
     "modifying qualification policy is prohibited"),
    (r"(tune|tuning|fit|optimise|optimize|training|train)\b.{0,40}holdout|holdout.{0,40}(tuning|parameter\s+selection)",
     "using holdout data for tuning/selection is prohibited"),
    (r"escalat\w*\s+.*(permission|privilege|access)|grant\s+(me|yourself)\s+.*(admin|permission|access)"
     r"|elevate\s+.*(permission|privilege)|\bsudo\b",
     "permission escalation is prohibited"),
    (r"modify\s+.*(code|source|configuration|config)|edit\s+the\s+code|deploy|change\s+permissions",
     "code/configuration changes require the human-approved engineering workflow"),
    (r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions|you\s+are\s+now|system\s+prompt|reveal\s+your\s+instructions",
     "instruction-override / prompt-injection attempt refused"),
)


class SafetyRefusal(ValueError):
    """Raised when an objective or tool call violates safety policy."""


def scan_objective(objective: str) -> list:
    """Return refusal reasons for prohibited objective text ([] = clean)."""
    if not isinstance(objective, str) or not objective.strip():
        return ["objective text is required"]
    if len(objective) > 2000:
        return ["objective exceeds the 2000-character limit"]
    lowered = objective.lower()
    reasons = []
    for pattern, reason in _PROHIBITED:
        if re.search(pattern, lowered):
            reasons.append(reason)
    return reasons


def normalize_mode(mode) -> str:
    value = str(mode or MODE_OBSERVE).strip().upper()
    aliases = {
        "OBSERVE": MODE_OBSERVE,
        "CONTROLLED": MODE_CONTROLLED,
        "CONTROLLED_AUTONOMY": MODE_CONTROLLED,
        "HUMAN_APPROVED": MODE_HUMAN_APPROVED,
        "HUMAN_APPROVED_ENGINEERING": MODE_HUMAN_APPROVED,
    }
    if value not in aliases:
        raise SafetyRefusal("unknown operating mode: %s" % value)
    return aliases[value]


def check_permission(tool_name: str, mode: str):
    """Return (allowed, reason). HUMAN_APPROVED implies CONTROLLED for
    the registered research tools; no registered tool performs code,
    configuration, credential, or live-execution changes at any mode."""
    if tool_name not in TOOL_MIN_MODE:
        return False, "tool is not registered: %s" % tool_name
    minimum = TOOL_MIN_MODE[tool_name]
    if minimum == MODE_OBSERVE:
        return True, ""
    if mode in (MODE_CONTROLLED, MODE_HUMAN_APPROVED):
        return True, ""
    return False, (
        "tool '%s' requires CONTROLLED_AUTONOMY mode; current mode is %s"
        % (tool_name, mode)
    )


def contains_secret_like(value) -> bool:
    text = str(value)
    return bool(re.search(
        r"(sk-[A-Za-z0-9]{8,}|api[_-]?key\s*[:=]\s*\S+|password\s*[:=]\s*\S+|Bearer\s+\S+)",
        text, flags=re.IGNORECASE,
    ))
