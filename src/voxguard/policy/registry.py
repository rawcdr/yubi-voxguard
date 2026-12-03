"""Policy registry loader for configurable versioned policy packs."""

import json
from importlib import resources

from voxguard.domain.enums import PolicyCategory, Severity
from voxguard.domain.policy import PolicyDefinition, RuleConfig


def load_default_policy_pack() -> list[PolicyDefinition]:
    """Load and validate the default demonstration policy pack from JSON config."""
    pack_file = resources.files("voxguard.policy").joinpath("default_pack.json")
    raw_items = json.loads(pack_file.read_text(encoding="utf-8"))

    policies: list[PolicyDefinition] = []
    for item in raw_items:
        rules = tuple(RuleConfig.from_dict(r) for r in item["rules"])
        from uuid import UUID

        policies.append(
            PolicyDefinition(
                id=UUID(item["id"]),
                name=str(item["name"]),
                description=str(item["description"]),
                category=PolicyCategory(item["category"]),
                severity=Severity(item["severity"]),
                enabled=bool(item.get("enabled", True)),
                version=int(item.get("version", 1)),
                rules=rules,
            )
        )
    return policies
