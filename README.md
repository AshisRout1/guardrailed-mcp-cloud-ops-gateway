# Guardrailed MCP Cloud Ops Gateway

A small Python MCP server and MCP client demonstrating scoped AWS context, an explicit approval queue for a single change operation, and an append-only, hash-chained local audit log.

## Safety model

- The MCP server exposes only instance inventory and CloudWatch alarm summaries as read tools.
- A client can request an EC2 reboot, but that call only creates a pending proposal.
- A separate operator CLI running on the gateway host must approve or deny the exact proposal. Approval is not exposed as an MCP tool.
- Only after approval can an MCP client execute the proposal. The server checks the pending state, expiry, operation, instance allowlist, then calls EC2.
- AWS IAM remains the final permission boundary. The sample policy grants reboot only on tagged instance ARNs; set the instance allowlist in the server environment too.
- Every proposal, approval/denial, and execution outcome is recorded in SQLite. Update/delete triggers prevent ordinary SQL edits to audit rows; the hash chain makes accidental or unsophisticated tampering detectable. This local file is not a tamper-proof or centralized audit system.

This is a reference starter, not a production authorization service. Run the operator CLI on a locked-down host, protect the SQLite file, use short-lived AWS credentials, and forward audit events to a centrally managed log service for production.

## Requirements

- Python 3.11+
- An AWS role or profile with only the actions in `iam-policy.example.json`
- The AWS instances you intend to manage tagged `AgentOpsApproved=true`

## Install

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -e .
copy .env.example .env
```

Set `AWS_REGION`, `GATEWAY_INSTANCE_ALLOWLIST`, `GATEWAY_APPROVERS`, and `GATEWAY_AUDIT_DB` in `.env`. Use an AWS profile, IAM Identity Center, or workload identity; do not put access keys in the repository. The MCP client subprocess receives only the environment values explicitly listed in `client.py`.

## Try the MCP client

With a valid AWS profile and one or more allowed instance IDs:

```bash
python -m gateway.client
python -m gateway.client --propose-reboot i-0123456789abcdef0 --reason "Approved maintenance window"
```

The first command calls the read-only inventory tool. The second creates a pending request and prints its request ID; it does not reboot anything.

## Human approval and execution

On the gateway host, an operator listed in `GATEWAY_APPROVERS` reviews the request and runs:

```bash
python -m gateway.operator approve REQUEST_ID
# or
python -m gateway.operator deny REQUEST_ID
```

The CLI displays the operation, target, and reason, then requires the operator to type the exact confirmation phrase. After approval, an MCP client can run:

```bash
python -m gateway.client --execute-approved REQUEST_ID
```

Approvals expire after 15 minutes. Execution claims an approved request before calling AWS, so a repeated execution call cannot replay it. Denials and failed AWS calls are audited.

## Run in an MCP host

The server uses the Python MCP SDK's stdio transport. Example server entry:

```json
{
  "mcpServers": {
    "guardrailed-cloud-ops": {
      "command": "python",
      "args": ["-m", "gateway.server"],
      "env": {
        "AWS_REGION": "us-east-1",
        "GATEWAY_INSTANCE_ALLOWLIST": "i-0123456789abcdef0",
        "GATEWAY_AUDIT_DB": "C:/secure/guardrailed-gateway/audit.sqlite3"
      }
    }
  }
}
```

Use the absolute path to the virtual environment's Python executable in the MCP host configuration. The MCP host environment is part of the trust boundary: only trusted local clients should be allowed to launch this server.

## Permissions and limits

See `iam-policy.example.json` for the sample AWS permissions. Replace account, region, and instance ARNs before use. The policy is illustrative and must be reviewed against your account and AWS authorization requirements. IAM policy enforcement and the application allowlist are both required; neither substitutes for the other.

The demo contains one change operation (reboot), no generic shell, no arbitrary AWS action forwarding, no MCP approval tool, no HTTP listener, and no production identity federation. A stdio deployment relies on the OS and MCP host to control who can start the server. Expand the operation allowlist only after adding a distinct approval flow and IAM resources for each operation.
