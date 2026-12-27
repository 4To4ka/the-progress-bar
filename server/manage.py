"""Administrative commands for an operator with access to the server database."""
import argparse
from getpass import getpass
import os

from .database import Database, database_url


def main():
    parser = argparse.ArgumentParser(description="Provision a Progress Bar account")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add-user", help="Create an owner and set a password interactively")
    add.add_argument("username")
    args = parser.parse_args()
    password = getpass("Password (12–256 characters): ")
    if password != getpass("Confirm password: "):
        parser.error("Passwords do not match")
    try:
        db = Database(database_url(), os.getenv("PBAR_MODE", "personal"))
        db.add_user(args.username, password)
    except (ValueError, KeyError) as error:
        parser.error(str(error))
    print("Owner created. Open /activate to authorize a device.")


if __name__ == "__main__":
    main()
