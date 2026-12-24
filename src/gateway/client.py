from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from dotenv import load_dotenv
from mcp import Client, StdioServerParameters


def _server_parameters() -> StdioServerParameters:
    load_dotenv()
    server_env = {
        key: os.environ[key]
        for key in (
            "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE", "AWS_CONFIG_FILE",
            "AWS_SHARED_CREDENTIALS_FILE", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN", "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE",
            "GATEWAY_INSTANCE_ALLOWLIST", "GATEWAY_APPROVERS", "GATEWAY_AUDIT_DB", "GATEWAY_CALLER_ID",
        )
        if key in os.environ
    }
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "gateway.server"],
        env=server_env,
    )


async def _run(args: argparse.Namespace) -> None:
    async with Client(_server_parameters()) as client:
        if args.propose_reboot:
            result = await client.call_tool(
                "request_instance_reboot",
                {"instance_id": args.propose_reboot, "reason": args.reason},
            )
        elif args.execute_approved:
            result = await client.call_tool(
                "execute_approved_operation", {"request_id": args.execute_approved}
            )
        else:
            result = await client.call_tool("list_scoped_instances", {})
        print(json.dumps(result.structured_content or [getattr(item, "text", str(item)) for item in result.content],
                         indent=2, ensure_ascii=False, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(description="Example MCP client for the guarded cloud gateway")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--propose-reboot", metavar="INSTANCE_ID")
    action.add_argument("--execute-approved", metavar="REQUEST_ID")
    parser.add_argument("--reason", default="Requested by operator for maintenance")
    asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    main()
