import mysql.connector

try:
    db = mysql.connector.connect(
        host="localhost",
        user="root",
        password="Faizis12345@",  # Masukkan kata laluan terus di sini
        database="nfcguard_db"
    )

    if db.is_connected():
        print("Berjaya sambung ke MySQL!")

        cursor = db.cursor()
        cursor.execute("SELECT * FROM students")

        students = cursor.fetchall()

        print("\nSenarai pelajar:")
        for student in students:
            print(student)

        cursor.close()
        db.close()

except mysql.connector.Error as error:
    print("Connection error:", error)