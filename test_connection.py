"""test_connection.py - Stage 1 check. Run: python test_connection.py"""

import config
import database

EXPECTED_TABLES = [
    "students", "lecturers", "courses", "course_offerings", "enrollments",
    "class_schedule", "class_sessions", "attendance", "absence_requests",
    "telegram_accounts",
]


def column_info(table: str, column: str) -> dict | None:
    return database.fetch_one(
        "SELECT IS_NULLABLE AS is_nullable FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s",
        (config.DB_NAME, table, column),
    )


def main() -> None:
    print("=== NFCGuard Stage 1: Database Check ===\n")

    # 1. Connection
    try:
        info = database.fetch_one(
            "SELECT DATABASE() AS db, VERSION() AS version, NOW() AS server_time"
        )
    except database.DatabaseError as err:
        print(f"[FAIL] Connection failed: {err}")
        return
    print("[OK]   Connected to MySQL")
    print(f"       Database    : {info['db']}")
    print(f"       MySQL ver.  : {info['version']}")
    print(f"       Server time : {info['server_time']}\n")

    # 2. Tables
    rows = database.fetch_all(
        "SELECT TABLE_NAME AS table_name FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = %s",
        (config.DB_NAME,),
    )
    found = {r["table_name"] for r in rows}
    missing = [t for t in EXPECTED_TABLES if t not in found]
    if missing:
        print(f"[FAIL] Missing tables: {', '.join(missing)}")
    else:
        print("[OK]   All 10 tables exist\n")

    # 3. Row counts (table names come from our fixed list above, not from users)
    print("Row counts:")
    for table in EXPECTED_TABLES:
        if table in found:
            result = database.fetch_one(f"SELECT COUNT(*) AS total FROM {table}")
            print(f"       {table:<20} {result['total']}")
    print()

    # 4. Column check: students.nfc_uid
    if column_info("students", "nfc_uid"):
        print("[OK]   students.nfc_uid exists")
    else:
        print("[TODO] students.nfc_uid is missing -> run the Step 5 migration")

    # 5. Column check: attendance.scan_time must allow NULL
    col = column_info("attendance", "scan_time")
    if col is None:
        print("[FAIL] attendance.scan_time not found")
    elif col["is_nullable"] == "YES":
        print("[OK]   attendance.scan_time allows NULL")
    else:
        print("[TODO] attendance.scan_time is NOT NULL -> run this as admin:")
        print("       ALTER TABLE attendance MODIFY scan_time DATETIME NULL;")

    print("\nDone.")


if __name__ == "__main__":
    main()