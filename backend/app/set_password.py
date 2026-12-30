"""For a forgotten password, on the computer the application runs on: python -m app.set_password name@example.com"""
import sys
from getpass import getpass

from app import accounts


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    user = accounts.find_user(sys.argv[1])
    if not user:
        sys.exit("There is no account with this e-mail address.")
    password = getpass("New password (not shown while typing): ")
    if password != getpass("Once more: "):
        sys.exit("The two passwords are different. Nothing was changed.")
    try:
        accounts.set_password(user, password)
    except ValueError as error:
        sys.exit(str(error))
    print("The password was changed.")


if __name__ == "__main__":
    main()
