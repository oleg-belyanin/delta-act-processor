"""Тест API обработки актов.

Использование:
  python test_api.py [путь_к_фото] [--url https://localhost] [--bearer TOKEN] [--api-key KEY]

Без фото — тестирует /health.
С фото — отправляет /process-act с X-Test-Mode=forced_ACCEPTED.

API снаружи доступен через nginx по HTTPS (порт 443) (внутренний 8000 не публикуется).
"""
import re
import os
import sys
from pathlib import Path

import functools
import os

import requests

# самоподписанный сертификат на пилоте: проверка включается переменной ACT_VERIFY_TLS=1
VERIFY_TLS = os.getenv("ACT_VERIFY_TLS") == "1"
if not VERIFY_TLS:
    requests.packages.urllib3.disable_warnings()
    requests.get = functools.partial(requests.get, verify=False)
    requests.post = functools.partial(requests.post, verify=False)

API_URL = "https://localhost"
IMAGE_PATH = None
BEARER = None
API_KEY = os.getenv("API_KEY", "")

args = sys.argv[1:]
for i, a in enumerate(args):
    if a == "--url" and i + 1 < len(args):
        API_URL = args[i + 1]
    elif a == "--bearer" and i + 1 < len(args):
        BEARER = args[i + 1]
    elif a == "--api-key" and i + 1 < len(args):
        API_KEY = args[i + 1]
    elif not a.startswith("--") and not IMAGE_PATH:
        IMAGE_PATH = a

headers = {}
if BEARER:
    headers["Authorization"] = f"Bearer {BEARER}"

# Health
print(f"--- Health: {API_URL}/health")
r = requests.get(f"{API_URL}/health", timeout=5)
print(f"  {r.status_code} {r.json()}")

# Login (если bearer не задан — входим под ADMIN_USERNAME / ADMIN_PASSWORD из окружения)
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
if not BEARER and ADMIN_PASSWORD:
    print(f"\n--- Login: {API_URL}/auth/login")
    r = requests.post(f"{API_URL}/auth/login", json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD}, timeout=5)
    if r.status_code == 200:
        data = r.json()
        BEARER = data["token"]
        headers["Authorization"] = f"Bearer {BEARER}"
        print(f"  OK: role={data['role']} username={data['username']}")
    else:
        print(f"  {r.status_code} {r.json()}")

# Acts list
if BEARER:
    print(f"\n--- Acts: {API_URL}/acts")
    r = requests.get(f"{API_URL}/acts", headers=headers, timeout=5)
    print(f"  {r.status_code} total={r.json().get('total', '?')}")

# Process act
if IMAGE_PATH:
    print(f"\n--- Process: {API_URL}/process-act (X-Test-Mode forced_ACCEPTED)")
    stroybat_headers = {"X-Test-Mode": "forced_ACCEPTED"}
    if API_KEY:
        stroybat_headers["Authorization"] = f"Bearer {API_KEY}"
    with open(IMAGE_PATH, "rb") as f:
        files = {"image": (IMAGE_PATH, f, "image/jpeg")}
        # request_id: только [A-Za-z0-9._-], <=100 символов
        stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(IMAGE_PATH).stem)[:80]
        data = {
            "request_id": f"TEST-{stem}",
            "engineer_id": "TEST-ENG",
            "act_number": "СЗ-TEST01",
        }
        r = requests.post(
            f"{API_URL}/process-act",
            headers=stroybat_headers,
            data=data,
            files=files,
            timeout=30,
        )
        print(f"  {r.status_code} {r.json().get('status')} — {r.json().get('message')}")

print("\nDone.")
