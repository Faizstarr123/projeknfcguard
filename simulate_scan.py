"""simulate_scan.py - Pretends to be the ESP32.  Usage: python simulate_scan.py 04AA0001"""

import sys

import requests

import config

URL = f"http://localhost:{config.BACKEND_PORT}/api/scan"


def main() -> None:
    if len(sys.argv) != 2:
        print("Usage: python simulate_scan.py <CARD_UID>")
        return

    try:
        response = requests.post(
            URL,
            json={"uid": sys.argv[1]},
            headers={"X-API-Key": config.ESP32_API_KEY},
            timeout=5,
        )
    except requests.RequestException:
        print("Cannot reach the backend. Is 'python backend.py' running?")
        return

    try:
        body = response.json()
    except ValueError:
        body = response.text
    print(f"HTTP {response.status_code}: {body}")


if __name__ == "__main__":
    main()