"""seed_data.py - Fill NFCGuard with realistic sample data.

Run:  python seed_data.py
Safe to run again: it skips anything that already exists.
"""

import random
from datetime import datetime, timedelta

import database
from services import attendance_service as att
from services import auth_service

SEMESTER = "2026/2027"
ROOM = "FTMK-01"
WEEKS_OF_HISTORY = 4
CLEAN_OLD_SESSIONS = True  # delete old sessions/attendance first

rng = random.Random(2026)  # same "random" data every time

# (lecturer_id, name, username). Password = username + "@123"
NEW_LECTURERS = [
    ("L003", "Dr Norasyikin", "norasyikin"),
    ("L004", "Dr Jack", "jack"),
    ("L005", "Dr Rizuan", "rizuan"),
]

NEW_COURSES = [
    ("BITD2113", "Data Structures and Algorithms", 3),
    ("BITM2213", "Software Engineering", 3),
]

NEW_STUDENT_NAMES = [
    "Muhammad Haziq", "Nurul Izzati", "Ahmad Danial", "Siti Zulaikha",
    "Mohd Firdaus", "Nur Aina", "Amirul Hakim", "Farah Nadia",
    "Hafiz Rahman", "Nurul Huda", "Zulhilmi Yusof", "Aisyah Humaira",
    "Irfan Syafiq", "Balqis Aminah", "Khairul Anuar", "Nabila Sofea",
    "Syafiq Azman", "Hanis Qistina", "Aiman Hakimi", "Sarah Izzatul",
    "Faizal Idris", "Liyana Mazlan", "Azri Iskandar", "Maisarah Johari",
    "Daniel Haikal", "Wan Nurin", "Imran Hadi", "Puteri Alya",
    "Luqman Hakim", "Aqilah Zahra", "Hazim Naufal", "Syuhada Rosli",
    "Adli Rahim", "Dania Farhana", "Ridhwan Shah",
]  # 35 names = students 6 to 40

# day: 1 = Monday ... 5 = Friday.  students = positions in the 40-student list
OFFERINGS = [
    # course,     lecturer, section, day, start,      end,        students
    ("BITU1013", "L001", "S1", 1, "10:00:00", "12:00:00", range(0, 20)),
    ("BITP1113", "L002", "S1", 1, "14:00:00", "16:00:00", range(0, 20)),
    ("BITS1213", "L002", "S1", 2, "10:00:00", "12:00:00", range(0, 15)),
    ("BITU1013", "L003", "S2", 3, "10:00:00", "12:00:00", range(20, 40)),
    ("BITD2113", "L003", "S1", 3, "14:00:00", "16:00:00", range(10, 35)),
    ("BITP1113", "L004", "S2", 4, "10:00:00", "12:00:00", range(20, 40)),
    ("BITM2213", "L004", "S1", 4, "14:00:00", "16:00:00", range(5, 30)),
    ("BITS1213", "L005", "S2", 5, "08:00:00", "10:00:00", range(15, 40)),
]

STUDENT_IDS = [f"B03261{n:04d}" for n in range(1, 41)]


def to_t(text: str):
    return datetime.strptime(text, "%H:%M:%S").time()


# ---------------------------------------------------------------
def clean_old() -> None:
    print("Deleting old absence requests, attendance and sessions...")
    database.execute("DELETE FROM absence_requests")
    database.execute("DELETE FROM attendance")
    database.execute("DELETE FROM class_sessions")


def seed_lecturers() -> None:
    for lid, name, username in NEW_LECTURERS:
        found = database.fetch_one(
            "SELECT lecturer_id FROM lecturers "
            "WHERE lecturer_id = %s OR username = %s",
            (lid, username),
        )
        if found:
            print(f"  lecturer {username}: already exists, skipped")
            continue
        database.execute(
            "INSERT INTO lecturers "
            "(lecturer_id, lecturer_name, email, username, password_hash) "
            "VALUES (%s, %s, %s, %s, %s)",
            (lid, name, f"{username}@example.com", username,
             auth_service.hash_password(f"{username}@123")),
        )
        print(f"  lecturer {username}: created (password {username}@123)")


def seed_courses() -> None:
    for cid, name, credits in NEW_COURSES:
        if database.fetch_one(
            "SELECT course_id FROM courses WHERE course_id = %s", (cid,)
        ):
            continue
        database.execute(
            "INSERT INTO courses (course_id, course_name, credit_hours) "
            "VALUES (%s, %s, %s)",
            (cid, name, credits),
        )
        print(f"  course {cid}: created")


def seed_students() -> None:
    created = 0
    for number, sid in enumerate(STUDENT_IDS, start=1):
        uid = f"04AA{number:04d}"
        if number <= 5:
            # Existing students: only fill the card UID if it is empty
            database.execute(
                "UPDATE students SET nfc_uid = %s "
                "WHERE student_id = %s AND nfc_uid IS NULL",
                (uid, sid),
            )
            continue
        if database.fetch_one(
            "SELECT student_id FROM students WHERE student_id = %s", (sid,)
        ):
            continue
        database.execute(
            "INSERT INTO students (student_id, student_name, email, nfc_uid) "
            "VALUES (%s, %s, %s, %s)",
            (sid, NEW_STUDENT_NAMES[number - 6],
             f"{sid.lower()}@student.example.com", uid),
        )
        created += 1
    print(f"  students: {created} created")


def ensure_offering(course: str, lecturer: str, section: str) -> int:
    row = database.fetch_one(
        "SELECT offering_id FROM course_offerings "
        "WHERE course_id = %s AND section = %s AND semester = %s",
        (course, section, SEMESTER),
    )
    if row:
        return row["offering_id"]
    _, new_id = database.execute(
        "INSERT INTO course_offerings (course_id, lecturer_id, semester, section) "
        "VALUES (%s, %s, %s, %s)",
        (course, lecturer, SEMESTER, section),
    )
    return new_id


def ensure_schedule(offering_id: int, day: int, start: str, end: str) -> int:
    row = database.fetch_one(
        "SELECT schedule_id FROM class_schedule "
        "WHERE offering_id = %s AND day_of_week = %s",
        (offering_id, day),
    )
    if row:
        return row["schedule_id"]
    _, new_id = database.execute(
        "INSERT INTO class_schedule "
        "(offering_id, day_of_week, start_time, end_time, room) "
        "VALUES (%s, %s, %s, %s, %s)",
        (offering_id, day, start, end, ROOM),
    )
    return new_id


def ensure_enrollments(offering_id: int, positions) -> None:
    with database.get_db() as conn:
        cur = conn.cursor()
        cur.executemany(
            "INSERT IGNORE INTO enrollments (offering_id, student_id) VALUES (%s, %s)",
            [(offering_id, STUDENT_IDS[i]) for i in positions],
        )
        cur.close()


def seed_history(entries: list[dict], rates: dict) -> int:
    today = att.now_local().date()
    created = 0
    with database.get_db() as conn:
        cur = conn.cursor(buffered=True)
        for e in entries:
            delta = (today.isoweekday() - e["day"]) % 7 or 7
            last = today - timedelta(days=delta)

            cur.execute(
                "SELECT student_id FROM enrollments "
                "WHERE offering_id = %s ORDER BY student_id",
                (e["offering_id"],),
            )
            students = [r[0] for r in cur.fetchall()]

            for week in range(WEEKS_OF_HISTORY):
                day = last - timedelta(days=7 * week)
                cur.execute(
                    "SELECT 1 FROM class_sessions "
                    "WHERE schedule_id = %s AND class_date = %s",
                    (e["schedule_id"], day),
                )
                if cur.fetchone():
                    continue
                cur.execute(
                    "INSERT INTO class_sessions "
                    "(offering_id, schedule_id, class_date, start_time, end_time, status) "
                    "VALUES (%s, %s, %s, %s, %s, 'Ended')",
                    (e["offering_id"], e["schedule_id"], day, e["start"], e["end"]),
                )
                session_id = cur.lastrowid
                start_dt = datetime.combine(day, e["start"])

                rows = []
                for sid in students:
                    if rng.random() < rates.get(sid, 0.85):
                        scan = start_dt + timedelta(seconds=rng.randint(0, 900))
                        rows.append((session_id, sid, scan, "Present"))
                    else:
                        rows.append((session_id, sid, None, "Absent"))
                cur.executemany(
                    "INSERT INTO attendance (session_id, student_id, scan_time, status) "
                    "VALUES (%s, %s, %s, %s)",
                    rows,
                )
                created += 1
        cur.close()
    return created


def check_overlaps() -> None:
    clashes = database.fetch_all(
        "SELECT a.schedule_id AS a_id, b.schedule_id AS b_id "
        "FROM class_schedule a JOIN class_schedule b "
        "  ON a.day_of_week = b.day_of_week AND a.schedule_id < b.schedule_id "
        " AND a.start_time < b.end_time AND b.start_time < a.end_time "
        "WHERE a.room = %s AND b.room = %s",
        (ROOM, ROOM),
    )
    if clashes:
        print("WARNING: these timetable slots overlap in the same room:")
        for c in clashes:
            print(f"   schedule {c['a_id']} and schedule {c['b_id']}")
    else:
        print("  timetable check: no overlaps in", ROOM)


def main() -> None:
    print("=== NFCGuard: Sample Data ===\n")
    if CLEAN_OLD_SESSIONS:
        answer = input(
            "This DELETES all old sessions and attendance. Type YES to continue: "
        )
        if answer.strip() != "YES":
            print("Cancelled. Nothing was changed.")
            return
        clean_old()

    print("\nLecturers")
    seed_lecturers()
    print("Courses")
    seed_courses()
    print("Students")
    seed_students()

    print("Offerings, timetable and enrolments")
    entries = []
    for course, lecturer, section, day, start, end, positions in OFFERINGS:
        offering_id = ensure_offering(course, lecturer, section)
        schedule_id = ensure_schedule(offering_id, day, start, end)
        ensure_enrollments(offering_id, positions)
        entries.append({
            "offering_id": offering_id, "schedule_id": schedule_id,
            "day": day, "start": to_t(start), "end": to_t(end),
        })
        print(f"  {course} {section} ({lecturer}): offering {offering_id}")

    check_overlaps()

    print("\nAttendance history")
    rates = {sid: rng.uniform(0.55, 0.98) for sid in STUDENT_IDS}
    created = seed_history(entries, rates)
    print(f"  {created} past class sessions created")

    print("\nDone. Logins: lecturer1, faiz (existing passwords), "
          "norasyikin, jack, rizuan (username@123)")


if __name__ == "__main__":
    try:
        main()
    except database.DatabaseError as err:
        print(f"\nDatabase error: {err}")