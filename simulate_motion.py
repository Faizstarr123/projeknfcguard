"""simulate_motion.py - Pretends to be the ESP32 PIR sensor.  Usage: python simulate_motion.py"""

import requests

import config

URL = f"http://localhost:{config.BACKEND_PORT}/api/motion"


def main() -> None:
    try:
        response = requests.post(
            URL, json={}, headers={"X-API-Key": config.ESP32_API_KEY}, timeout=5
        )
    except requests.RequestException:
        print("Cannot reach the backend. Is 'python backend.py' running?")
        return
    print(f"HTTP {response.status_code}: {response.text.strip()}")
    print(f"Motion stays valid for {config.PIR_WINDOW_SECONDS} seconds.")


if __name__ == "__main__":
    main()