from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
from mcp.server.mcpserver import MCPServer

from gateway.audit import append_event, connect
from gateway.config import load_settings

settings = load_settings()
mcp = MCPServer(
    "Guardrailed Cloud Ops Gateway",
    instructions=(
        "Read-only AWS context is available. Change requests create pending proposals only. "
        "Execution succeeds only after a separate human operator approval."
    ),
)

session = boto3.Session(profile_name=settings.profile, region_name=settings.region)
ec2 = session.client("ec2")
cloudwatch = session.client("cloudwatch")


def _require_allowlist() -> list[str]:
    if not settings.instance_allowlist:
        raise ValueError("GATEWAY_INSTANCE_ALLOWLIST must contain at least one instance ID")
    return sorted(settings.instance_allowlist)


@mcp.tool()
def list_scoped_instances() -> list[dict[str, str]]:
    """List state and type for the gateway's explicitly allowlisted EC2 instances."""
    ids = _require_allowlist()
    response = ec2.describe_instances(InstanceIds=ids)
    instances = []
    for reservation in response.get("Reservations", []):
        for item in reservation.get("Instances", []):
            instances.append(
                {
                    "instance_id": item["InstanceId"],
                    "state": item.get("State", {}).get("Name", "unknown"),
                    "instance_type": item.get("InstanceType", "unknown"),
                    "availability_zone": item.get("Placement", {}).get("AvailabilityZone", "unknown"),
                }
            )
    return instances


@mcp.tool()
def list_alarm_summary() -> list[dict[str, str]]:
    """Read up to 50 CloudWatch alarm names and current states."""
    response = cloudwatch.describe_alarms(MaxRecords=50)
    alarms: list[dict[str, str]] = []
    for item in response.get("MetricAlarms", []):
        alarms.append({"name": item.get("AlarmName", ""), "state": item.get("StateValue", "UNKNOWN")})
    for item in response.get("CompositeAlarms", []):
        alarms.append({"name": item.get("AlarmName", ""), "state": item.get("StateValue", "UNKNOWN")})
    return alarms[:50]


@mcp.tool()
def request_instance_reboot(instance_id: str, reason: str) -> dict[str, Any]:
    """Create a pending reboot proposal. This tool never performs the reboot."""
    if instance_id not in settings.instance_allowlist:
        raise ValueError("Instance is outside the configured application allowlist")
    clean_reason = " ".join(reason.split())
    if not clean_reason or len(clean_reason) > 500:
        raise ValueError("Reason must contain 1 to 500 characters")
    now = datetime.now(timezone.utc)
    request_id = str(uuid.uuid4())
    expires_at = now + timedelta(minutes=15)
    db = connect(settings.audit_db)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO operations
               (request_id, operation, instance_id, reason, requested_by, status, created_at, expires_at)
               VALUES (?, 'reboot_instance', ?, ?, ?, 'PENDING', ?, ?)""",
            (request_id, instance_id, clean_reason, settings.caller_id, now.isoformat(), expires_at.isoformat()),
        )
        append_event(
            db, actor=settings.caller_id, event_type="operation_requested", request_id=request_id,
            details={"operation": "reboot_instance", "instance_id": instance_id, "reason": clean_reason},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return {
        "request_id": request_id,
        "status": "PENDING",
        "operation": "reboot_instance",
        "instance_id": instance_id,
        "expires_at": expires_at.isoformat(),
        "next_step": "A trusted operator must approve this request with the separate gateway.operator CLI.",
    }


@mcp.tool()
def execute_approved_operation(request_id: str) -> dict[str, str]:
    """Execute an approved, unexpired reboot proposal once; requires prior operator approval."""
    now = datetime.now(timezone.utc)
    db = connect(settings.audit_db)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM operations WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            raise ValueError("Operation request was not found")
        if row["status"] != "APPROVED":
            raise ValueError(f"Operation must be APPROVED before execution (current status: {row['status']})")
        if datetime.fromisoformat(row["expires_at"]) <= now:
            db.execute("UPDATE operations SET status='EXPIRED' WHERE request_id=?", (request_id,))
            append_event(db, actor=settings.caller_id, event_type="operation_expired", request_id=request_id,
                         details={"operation": row["operation"], "instance_id": row["instance_id"]})
            db.commit()
            raise ValueError("Operation approval has expired")
        if row["operation"] != "reboot_instance" or row["instance_id"] not in settings.instance_allowlist:
            raise ValueError("Operation no longer matches the gateway allowlist")
        db.execute("UPDATE operations SET status='EXECUTING' WHERE request_id=?", (request_id,))
        append_event(db, actor=settings.caller_id, event_type="operation_execution_started", request_id=request_id,
                     details={"operation": row["operation"], "instance_id": row["instance_id"]})
        instance_id = row["instance_id"]
        db.commit()
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise
    finally:
        db.close()

    db = connect(settings.audit_db)
    try:
        ec2.reboot_instances(InstanceIds=[instance_id])
        status, event = "EXECUTED", "operation_execution_succeeded"
        details = {"operation": "reboot_instance", "instance_id": instance_id}
    except Exception as exc:
        status, event = "FAILED", "operation_execution_failed"
        # Record the AWS error class, not the full message, which may include request details.
        details = {"operation": "reboot_instance", "instance_id": instance_id, "error_type": type(exc).__name__}
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("UPDATE operations SET status=? WHERE request_id=? AND status='EXECUTING'", (status, request_id))
        append_event(db, actor=settings.caller_id, event_type=event, request_id=request_id, details=details)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.close()
    if status == "FAILED":
        return {"request_id": request_id, "status": status, "error": details["error_type"]}
    return {"request_id": request_id, "status": status, "instance_id": instance_id}


def main() -> None:
    # stdio keeps the demo local to its trusted MCP host.
    mcp.run()


if __name__ == "__main__":
    main()
