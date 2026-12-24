from __future__ import annotations

import argparse
import getpass
import sys
from datetime import datetime, timezone

from gateway.audit import append_event, connect, verify_chain
from gateway.config import load_settings


def _operator_name() -> str:
    return getpass.getuser().casefold()


def main() -> None:
    parser = argparse.ArgumentParser(description="Approve or deny a pending gateway operation")
    parser.add_argument("decision", choices=("approve", "deny", "verify-audit"))
    parser.add_argument("request_id", nargs="?")
    args = parser.parse_args()
    settings = load_settings()
    if args.decision == "verify-audit":
        valid, count = verify_chain(settings.audit_db)
        print(f"Audit chain {'valid' if valid else 'INVALID'}; checked {count} events")
        raise SystemExit(0 if valid else 2)
    if not args.request_id:
        parser.error("request_id is required for approve or deny")
    if not sys.stdin.isatty():
        raise SystemExit("Approval must be entered interactively on the gateway host")
    operator = _operator_name()
    if operator not in settings.approvers:
        raise SystemExit(f"Operator '{operator}' is not in GATEWAY_APPROVERS")

    db = connect(settings.audit_db)
    try:
        row = db.execute("SELECT * FROM operations WHERE request_id=?", (args.request_id,)).fetchone()
        if row is None:
            raise SystemExit("Request not found")
        if row["status"] != "PENDING":
            raise SystemExit(f"Request is {row['status']}; only PENDING requests can be reviewed")
        if datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc):
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("UPDATE operations SET status='EXPIRED' WHERE request_id=?", (args.request_id,))
                append_event(db, actor=operator, event_type="operation_expired", request_id=args.request_id,
                             details={"operation": row["operation"], "instance_id": row["instance_id"]})
                db.commit()
            except Exception:
                db.rollback()
                raise
            raise SystemExit("Request expired before review")
        print("Review this requested operation:")
        print(f"  operation: {row['operation']}")
        print(f"  instance:  {row['instance_id']}")
        print(f"  reason:    {row['reason']}")
        decision = args.decision.upper()
        expected = f"{decision} {args.request_id}"
        if input(f"Type '{expected}' to continue: ").strip() != expected:
            raise SystemExit("Confirmation did not match; no decision recorded")
        status = "APPROVED" if args.decision == "approve" else "DENIED"
        db.execute("BEGIN IMMEDIATE")
        try:
            changed = db.execute(
                """UPDATE operations SET status=?, approved_by=?, approved_at=?
                   WHERE request_id=? AND status='PENDING'""",
                (status, operator, datetime.now(timezone.utc).isoformat(), args.request_id),
            ).rowcount
            if changed != 1:
                raise SystemExit("Request state changed; no decision recorded")
            append_event(
                db, actor=operator, event_type=f"operation_{args.decision}d", request_id=args.request_id,
                details={"operation": row["operation"], "instance_id": row["instance_id"]},
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    finally:
        db.close()
    print(f"Request {status.lower()}.")


if __name__ == "__main__":
    main()
