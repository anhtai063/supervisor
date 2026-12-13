"""Create the first administrator account from the host, without the shared management secret.

Usage (run where SUPERVISOR_POSTGRES_DSN points at the management database):
    python tools/create_first_admin.py USERNAME            # prompts twice for the password
    python tools/create_first_admin.py USERNAME --password-stdin   # reads one line from stdin

The password is never accepted on the command line and is never printed. The command only works while
no account exists; it is recorded in the management audit like any other account creation.
"""
import argparse
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'backend'))


def read_password(from_stdin):
    if from_stdin:
        return sys.stdin.readline().rstrip('\r\n')
    first = getpass.getpass('Password: ')
    if first != getpass.getpass('Repeat password: '):
        raise SystemExit('The passwords do not match.')
    return first


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('username')
    parser.add_argument('--password-stdin', action='store_true', help='read the password from one line of stdin')
    args = parser.parse_args(argv)
    dsn = os.environ.get('SUPERVISOR_POSTGRES_DSN')
    if not dsn:
        raise SystemExit('SUPERVISOR_POSTGRES_DSN is not set.')
    password = read_password(args.password_stdin)
    import psycopg
    from modules.bootstrap.infrastructure import accounts
    try:
        with psycopg.connect(dsn) as db:  # commits on success, rolls back on error
            accounts.create_account(db, args.username, password, 'admin')
    except accounts.AccountError as exc:
        raise SystemExit('Not created: ' + str(exc))
    print('Administrator created. Sign in to the management UI with this username.')


if __name__ == '__main__':
    main()
