"""Operator commands.

python -m backend.cli create-admin --name "me"
python -m backend.cli reconcile
python -m backend.cli verify-audit
"""

import argparse
import json
import sys

from sqlalchemy import select

from backend.auth.api_keys import Role, create_key
from backend.data.database import transaction
from backend.data.tables import audit_heads
from backend.ledger.audit_log import verify_stream
from backend.payments.provider import get_provider
from backend.services.payments import reconcile


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentguard")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="Create the first admin key")
    admin.add_argument("--name", required=True)
    commands.add_parser("reconcile", help="Resolve payments with unknown outcome")
    commands.add_parser("verify-audit", help="Check every audit chain")
    args = parser.parse_args(argv)

    if args.command == "create-admin":
        with transaction() as connection:
            _, api_key = create_key(connection, name=args.name, roles={Role.ADMIN})
        print(api_key)
        print("Store this now. It cannot be shown again.", file=sys.stderr)
        return 0

    if args.command == "reconcile":
        print(json.dumps(reconcile(get_provider()), indent=2))
        return 0

    with transaction() as connection:
        streams = connection.execute(select(audit_heads.c.stream)).scalars().all()
    broken = {}
    for stream in streams:
        with transaction() as connection:
            result = verify_stream(connection, stream)
        if not result["valid"]:
            broken[stream] = result
    print(json.dumps({"streams": len(streams), "broken": broken}, indent=2))
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
