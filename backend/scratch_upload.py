"""Manual Day 3/4 check: upload a folder of olist_v1 files to the running API and poll status.

Usage (inside the api container): python scratch_upload.py <folder> <name>
"""

import os
import sys
import time
from pathlib import Path

import httpx

folder, name = Path(sys.argv[1]), sys.argv[2]
base = "http://localhost:8000/api"
token = httpx.post(
    f"{base}/auth/login",
    json={"email": os.environ["DEMO_EMAIL"], "password": os.environ["DEMO_PASSWORD"]},
).json()["access_token"]
headers = {"Authorization": f"Bearer {token}"}
files = [("files", (p.name, p.open("rb"), "text/csv")) for p in sorted(folder.glob("*.csv"))]
r = httpx.post(
    f"{base}/datasets",
    headers=headers,
    data={"name": name, "profile": "olist_v1"},
    files=files,
    timeout=600,
)
print("upload:", r.status_code, r.json())
ds = r.json()["dataset_id"]
last = None
for _ in range(int(os.environ.get("POLL_SECONDS", "60"))):
    d = httpx.get(f"{base}/datasets/{ds}", headers=headers).json()
    state = (d["status"], d["job"]["status"], d["job"]["stage"], d["job"]["attempt"])
    if state != last:
        print(
            time.strftime("%H:%M:%S"),
            "dataset={} job={} stage={} attempt={}".format(*state),
            d["job"]["error_message"] or "",
        )
        last = state
    if d["job"]["status"] in ("succeeded", "failed"):
        break
    time.sleep(1)
