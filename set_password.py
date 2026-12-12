"""set_password.py - Set a lecturer's password. Run: python set_password.py"""

import getpass

import database
from services import auth_service


def main() -> None:
    print("=== NFCGuard: Set Lecturer Password ===\n")
    username = input("Lecturer username (e.g. lecturer1): ").strip()

    if not auth_service.is_valid_username(username):
        print("Invalid username format.")
        return

    password = getpass.getpass("New password (hidden): ")
    confirm = getpass.getpass("Confirm password (hidden): ")

    if password != confirm:
        print("Passwords do not match.")
        return

    try:
        updated = auth_service.set_lecturer_password(username, password)
    except ValueError as err:
        print(err)
        return
    except database.DatabaseError as err:
        print(f"Database error: {err}")
        return

    if updated:
        print(f"\nPassword updated for '{username}'.")
    else:
        print(f"\nNo lecturer found with username '{username}'.")


if __name__ == "__main__":
    main()