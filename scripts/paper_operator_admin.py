"""Provision local PAPER lifecycle operators from an interactive terminal.

This command does not configure or authenticate any exchange/broker account.
It never accepts passwords as command-line arguments.
"""

import argparse
from getpass import getpass
import os
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core.paper_trading.operator_acl import (
    OperatorAclError,
    provision_auth_directory,
)
from core.paper_trading.operator_auth import (
    ROLE_ADMIN,
    ROLE_RESOLVER,
    OperatorAuthError,
    PaperOperatorAuth,
)


def _password(prompt):
    first = getpass(prompt)
    second = getpass("Confirm password: ")
    if first != second:
        raise ValueError("password entries do not match")
    return first


def main(argv=None):
    parser = argparse.ArgumentParser(description="Manage local PAPER operator accounts")
    parser.add_argument("--db", required=True, type=Path,
                        help="explicit local operator-auth database path")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("provision-directory",
                        help="create a new Windows auth directory with the configured SID policy")
    bootstrap = commands.add_parser("bootstrap-admin", help="provision the first administrator")
    bootstrap.add_argument("username")
    add = commands.add_parser("add", help="add a resolver or administrator")
    add.add_argument("username")
    add.add_argument("--role", choices=(ROLE_RESOLVER, ROLE_ADMIN), default=ROLE_RESOLVER)
    change = commands.add_parser("set-role", help="change an operator role")
    change.add_argument("operator_id")
    change.add_argument("role", choices=(ROLE_RESOLVER, ROLE_ADMIN))
    disable = commands.add_parser("disable", help="disable an operator and revoke sessions")
    disable.add_argument("operator_id")
    reset = commands.add_parser("reset-password", help="reset password and revoke sessions")
    reset.add_argument("operator_id")
    commands.add_parser("list", help="list account metadata without password material")
    args = parser.parse_args(argv)

    if not sys.stdin.isatty():
        parser.error("operator account management requires an interactive local terminal")
    owner_sid = os.environ.get("PAPER_OPERATOR_AUTH_OWNER_SID", "")
    allowed_sids = os.environ.get("PAPER_OPERATOR_AUTH_ALLOWED_SIDS", "")
    if args.command == "provision-directory":
        try:
            provision_auth_directory(
                args.db.parent,
                owner_sid=owner_sid,
                allowed_sids=allowed_sids,
            )
            print("PAPER operator-auth directory provisioned under the configured SID policy")
            return 0
        except OperatorAclError as exc:
            print("PAPER operator-auth directory provisioning refused: %s" % exc,
                  file=sys.stderr)
            return 2
    auth = PaperOperatorAuth(
        args.db,
        windows_owner_sid=owner_sid or None,
        windows_allowed_sids=allowed_sids or None,
    )
    try:
        if args.command == "bootstrap-admin":
            operator_id = auth.bootstrap_first_admin(args.username, _password("New admin password: "))
            print("PAPER administrator provisioned: %s" % operator_id)
            return 0
        admin_name = input("Administrator username: ")
        admin_password = getpass("Administrator password: ")
        _token, principal = auth.authenticate(admin_name, admin_password)
        auth.require(principal, ROLE_ADMIN)
        if args.command == "add":
            operator_id = auth.provision_operator(
                principal, args.username, _password("New operator password: "), role=args.role
            )
            print("PAPER operator provisioned: %s" % operator_id)
        elif args.command == "set-role":
            auth.set_operator_role(principal, args.operator_id, args.role)
            print("PAPER operator role updated")
        elif args.command == "disable":
            auth.disable_operator(principal, args.operator_id)
            print("PAPER operator disabled")
        elif args.command == "reset-password":
            auth.reset_password(principal, args.operator_id,
                                _password("New operator password: "))
            print("PAPER operator password reset; active sessions revoked")
        elif args.command == "list":
            for row in auth.operator_summaries():
                print("{operator_id} {username} {role} active={active}".format(**row))
        auth.logout(principal)
        return 0
    except (OperatorAuthError, ValueError) as exc:
        print("PAPER operator action refused: %s" % exc, file=sys.stderr)
        return 2
    finally:
        auth.close()


if __name__ == "__main__":
    raise SystemExit(main())
