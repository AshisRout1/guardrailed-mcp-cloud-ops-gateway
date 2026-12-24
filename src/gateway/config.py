from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    region: str
    profile: str | None
    instance_allowlist: frozenset[str]
    approvers: frozenset[str]
    audit_db: Path
    caller_id: str


def load_settings() -> Settings:
    load_dotenv()
    instances = frozenset(
        item.strip()
        for item in os.getenv("GATEWAY_INSTANCE_ALLOWLIST", "").split(",")
        if item.strip()
    )
    approvers = frozenset(
        item.strip().casefold()
        for item in os.getenv("GATEWAY_APPROVERS", "").split(",")
        if item.strip()
    )
    db = Path(os.getenv("GATEWAY_AUDIT_DB", "./var/gateway-audit.sqlite3")).expanduser()
    db.parent.mkdir(parents=True, exist_ok=True)
    return Settings(
        region=os.getenv("AWS_REGION", "us-east-1"),
        profile=os.getenv("AWS_PROFILE") or None,
        instance_allowlist=instances,
        approvers=approvers,
        audit_db=db,
        caller_id=os.getenv("GATEWAY_CALLER_ID", "local-mcp-client"),
    )
