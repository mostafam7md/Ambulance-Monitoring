"""Device credential management.

  python cli.py device create --name "Ambulance 7 bridge"
  python cli.py device list
  python cli.py device revoke dev_0123456789abcdef

The client_secret is printed once by `create`; only its argon2id hash is stored.
"""

import argparse
import asyncio
import os
import sys

from app.core.config import DEVICE_SCOPES
from app.core.security import hash_secret, new_client_id, new_client_secret
from app.db.session import SessionLocal, engine
from app.db.types import utcnow
from app.models import DeviceClient
from app.repositories import SqlDeviceClientRepository


async def create(name: str) -> None:
    client_id, secret = new_client_id(), new_client_secret()
    async with SessionLocal() as session, session.begin():
        await SqlDeviceClientRepository(session).add(DeviceClient(
            client_id=client_id, name=name, secret_hash=hash_secret(secret),
            scopes=" ".join(DEVICE_SCOPES), is_active=True,
        ))
    print("Device client created. Put these in bridge/.env — the secret is shown ONLY ONCE.\n")
    print(f"CLIENT_ID={client_id}")
    print(f"CLIENT_SECRET={secret}")
    print(f"\nscopes: {' '.join(DEVICE_SCOPES)}")


async def list_clients() -> None:
    async with SessionLocal() as session:
        clients = await SqlDeviceClientRepository(session).list_all()
    if not clients:
        print("No device clients.")
        return
    fmt = "{:<22} {:<8} {:<24} {:<20} {:<20} {}"
    print(fmt.format("CLIENT_ID", "ACTIVE", "NAME", "CREATED (UTC)", "LAST USED (UTC)", "REVOKED (UTC)"))
    ts = lambda d: d.strftime("%Y-%m-%d %H:%M:%S") if d else "-"  # noqa: E731
    for c in clients:
        print(fmt.format(c.client_id, "yes" if c.is_active else "no", c.name[:24],
                         ts(c.created_at), ts(c.last_used_at), ts(c.revoked_at)))


async def revoke(client_id: str) -> int:
    async with SessionLocal() as session, session.begin():
        ok = await SqlDeviceClientRepository(session).revoke(client_id, utcnow())
    print(f"Revoked {client_id}. Its tokens stop working immediately." if ok
          else f"No active client {client_id}.")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)  # a DB created here holds secret hashes: owner-only
    parser = argparse.ArgumentParser(prog="cli.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    groups = parser.add_subparsers(dest="group", required=True)
    device = groups.add_parser("device", help="manage device (bridge) credentials")
    cmds = device.add_subparsers(dest="cmd", required=True)
    c = cmds.add_parser("create", help="create a client; prints the secret once")
    c.add_argument("--name", required=True, help="human label, e.g. 'Ambulance 7 bridge'")
    cmds.add_parser("list", help="list clients (never shows secrets)")
    r = cmds.add_parser("revoke", help="deactivate a client immediately")
    r.add_argument("client_id")
    args = parser.parse_args(argv)

    async def run() -> int:
        try:
            if args.cmd == "create":
                await create(args.name)
            elif args.cmd == "list":
                await list_clients()
            else:
                return await revoke(args.client_id)
            return 0
        finally:
            await engine.dispose()

    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
