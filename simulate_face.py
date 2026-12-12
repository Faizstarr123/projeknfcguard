"""simulate_face.py - Pretends to be Laptop 1 (face recognised).

Usage: python simulate_face.py B032610001
       python simulate_face.py B032610001 0.82     (optional score)
"""

import sys

import requests

import config

URL = f"http://localhost:{config.BACKEND_PORT}/api/face"


def main() -> None:
    if len(sys.argv) not in (2, 3):
        print("Usage: python simulate_face.py <STUDENT_ID> [SCORE]")
        return
    try:
        score = float(sys.argv[2]) if len(sys.argv) == 3 else 0.8
    except ValueError:
        print("SCORE must be a number, for example 0.8")
        return

    try:
        response = requests.post(
            URL,
            json={"student_id": sys.argv[1], "score": score},
            headers={"X-API-Key": config.ESP32_API_KEY},
            timeout=5,
        )
    except requests.RequestException:
        print("Cannot reach the backend. Is 'python backend.py' running?")
        return
    print(f"HTTP {response.status_code}: {response.text.strip()}")
    print(f"The face stays valid for {config.FACE_WINDOW_SECONDS} seconds.")


if __name__ == "__main__":
    main()