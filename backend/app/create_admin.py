"""Makes the developer's own admin account, once, on the computer the application runs on: python -m app.create_admin name@example.com

This account has no plan limits and never pays. It cannot be made or given to anybody in the application itself.
Instead of this command, ADMIN_EMAIL and ADMIN_PASSWORD in .env make the same account when the application starts.
"""
import os
import sys
from getpass import getpass

from app import accounts


def from_settings() -> str | None:
    """Makes the account from ADMIN_EMAIL and ADMIN_PASSWORD, and says what happened. None: there was nothing to do.
    A mistake in the settings must not keep the application from starting for everybody else."""
    email, password = os.environ.get("ADMIN_EMAIL", "").strip(), os.environ.get("ADMIN_PASSWORD", "")
    if not email or not password or accounts.has_developer():
        return None
    try:
        accounts.add_developer(email, password)
    except (ValueError, accounts.AccountError) as error:
        return f"The admin account of ADMIN_EMAIL was not created. {error}"
    return "The admin account of ADMIN_EMAIL was created. You can now delete ADMIN_PASSWORD from the settings."


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    email = sys.argv[1]
    if accounts.has_developer():
        sys.exit("There already is a developer account. For a new password use: python -m app.set_password name@example.com")
    if accounts.find_user(email):
        sys.exit("This e-mail address already has a normal account, which stays as it is. Use another address for the admin account.")
    password = getpass("Password for the admin account (not shown while typing): ")
    if password != getpass("Once more: "):
        sys.exit("The two passwords are different. Nothing was changed.")
    try:
        accounts.add_developer(email, password)
    except (ValueError, accounts.AccountError) as error:
        sys.exit(str(error))
    print("The admin account was created. Restart the application, then sign in with it on the usual sign-in page.")


if __name__ == "__main__":
    main()
