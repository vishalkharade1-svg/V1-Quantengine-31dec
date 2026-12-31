"""Default-deny workstation role and permission mapping.

Existing PAPER operator roles are mapped explicitly and conservatively. These
grants are read-only; declaring future economic permissions never enables them.
"""

from __future__ import annotations

from types import MappingProxyType

from core.paper_trading.operator_auth import ROLE_ADMIN, ROLE_RESOLVER


READ_ONLY_OPERATOR = "READ_ONLY_OPERATOR"
RESEARCH_OPERATOR = "RESEARCH_OPERATOR"
PAPER_OPERATOR = "PAPER_OPERATOR"
RESOLVER_ADMIN = "RESOLVER_ADMIN"

READ_PERMISSIONS = frozenset({
    "workstation.read",
    "system.read",
    "market_data.read",
    "instruments.read",
    "strategies.read",
    "performance.read",
    "risk.read",
    "audit.read",
    "operations.read",
    "capabilities.read",
})
RESOLVER_PERMISSION = "paper_lifecycle.resolve"

STRATEGY_CONFIGURATION_PERMISSION = "strategies.configure"

ROLE_PERMISSIONS = MappingProxyType({
    READ_ONLY_OPERATOR: READ_PERMISSIONS | frozenset({
        "paper_lifecycle.read", RESOLVER_PERMISSION,
    }),
    RESEARCH_OPERATOR: READ_PERMISSIONS | frozenset({"research.read"}),
    PAPER_OPERATOR: READ_PERMISSIONS | frozenset({
        "paper_account.read", "paper_lifecycle.read",
    }),
    RESOLVER_ADMIN: READ_PERMISSIONS | frozenset({
        "research.read", "paper_account.read", "paper_lifecycle.read",
        "security.read", STRATEGY_CONFIGURATION_PERMISSION,
        RESOLVER_PERMISSION,
    }),
})

FUTURE_ECONOMIC_PERMISSIONS = frozenset({
    "paper_account.deposit",
    "paper_account.withdraw",
    "paper_order.submit",
    "paper_order.cancel",
    "paper_position.mutate",
    "exchange_connection.activate",
    "live_order.submit",
})

# Exchange credentials are available only in the explicitly selected local
# workstation profile. This permission never grants order placement and is
# added dynamically only to an authenticated PAPER_ADMIN session there.
LOCAL_DEVELOPMENT_PERMISSIONS = frozenset({
    "exchange_credentials.manage",
    "market_data.configure",
})

# The authenticated local PAPER administrator may start bounded diagnostic
# replays against local cache files. This grant is available only in the
# explicitly selected local-development profile; it does not grant execution.
LOCAL_RESEARCH_PERMISSIONS = frozenset({"research.run"})

# Local PAPER administrators may select the public candle transport and
# freshness limit for the next launcher start. This is configuration only;
# it does not start a feed or authorize strategy entries.
LOCAL_MARKET_DATA_PERMISSIONS = frozenset({"market_data.configure"})

# Local PAPER administrator may seed a not-yet-persisted per-instrument
# virtual account for the next launcher start. This grants no account mutation
# after a lifecycle account exists and no order/execution authority.
LOCAL_PAPER_ACCOUNT_PERMISSIONS = frozenset({"paper_account.configure"})

ALL_PERMISSIONS = frozenset().union(
    *ROLE_PERMISSIONS.values(), FUTURE_ECONOMIC_PERMISSIONS,
    LOCAL_DEVELOPMENT_PERMISSIONS, LOCAL_RESEARCH_PERMISSIONS,
    LOCAL_MARKET_DATA_PERMISSIONS, LOCAL_PAPER_ACCOUNT_PERMISSIONS,
)

# This mapping does not add privileges to the existing authentication store.
# PAPER_RESOLVER receives a narrowly scoped audited no-effect resolver grant.
# PAPER_ADMIN maps to the RESOLVER_ADMIN workstation role.
SOURCE_ROLE_TO_APPLICATION_ROLE = MappingProxyType({
    ROLE_RESOLVER: READ_ONLY_OPERATOR,
    ROLE_ADMIN: RESOLVER_ADMIN,
})

ROLE_DESCRIPTIONS = MappingProxyType({
    READ_ONLY_OPERATOR: "Read-only workstation snapshots plus audited no-effect lifecycle resolution.",
    RESEARCH_OPERATOR: "Read-only research access; no current source role maps to this role.",
    PAPER_OPERATOR: "Read-only PAPER account access; no economic mutation is enabled.",
    RESOLVER_ADMIN: "Broad read-only inspection plus configuration and audited no-effect lifecycle resolution.",
})


def permissions_for_source_role(source_role: str) -> tuple[str, frozenset[str]] | None:
    """Resolve only an explicitly mapped, server-authenticated source role."""
    application_role = SOURCE_ROLE_TO_APPLICATION_ROLE.get(source_role)
    if application_role is None:
        return None
    return application_role, ROLE_PERMISSIONS[application_role]


def permission_catalog() -> tuple[dict, ...]:
    rows = []
    for name in sorted(ALL_PERMISSIONS):
        future = name in FUTURE_ECONOMIC_PERMISSIONS
        roles = tuple(sorted(
            role for role, permissions in ROLE_PERMISSIONS.items()
            if name in permissions
        ))
        rows.append({
            "permission": name,
            "granted_to": (
                tuple(sorted(set(roles) | {RESOLVER_ADMIN}))
                if name in (LOCAL_DEVELOPMENT_PERMISSIONS |
                            LOCAL_RESEARCH_PERMISSIONS |
                            LOCAL_MARKET_DATA_PERMISSIONS |
                            LOCAL_PAPER_ACCOUNT_PERMISSIONS)
                else roles
            ),
            "default": "DENY",
            "availability": (
                "LOCAL_DEVELOPMENT_ONLY"
                if name in (LOCAL_DEVELOPMENT_PERMISSIONS |
                            LOCAL_RESEARCH_PERMISSIONS |
                            LOCAL_MARKET_DATA_PERMISSIONS |
                            LOCAL_PAPER_ACCOUNT_PERMISSIONS) else
                "RESOLVER_ONLY" if name == RESOLVER_PERMISSION else
                "DISABLED" if future else
                "CONFIGURATION_ONLY" if name == STRATEGY_CONFIGURATION_PERMISSION else
                "READ_ONLY"
            ),
            "permanently_denied_this_phase": name == "live_order.submit",
        })
    return tuple(rows)
