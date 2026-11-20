"""Builds a single self-contained demo page from real API responses of demo mode."""
import base64, json, os, re, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
from fastapi.testclient import TestClient
from app.demo import create_demo_app

with TestClient(create_demo_app()) as c:
    time.sleep(9)  # first poll of the simulated units
    snap = {"dashboard": c.get("/api/dashboard").json(), "automations": c.get("/api/automations").json(),
            "settings": c.get("/api/settings").json(), "costs": {}, "history": {}, "pods": [{"id": "demo-pod", "room": "Main Bedroom"}],
            "tapo": [{"id": "demo-tapo", "name": "Office sensor", "temperature": 23.4, "humidity": 58}],
            "maintenance": c.get("/api/maintenance").json(), "stats": {}}
    for r in ("day", "week", "month", "year"):
        snap["stats"][r] = c.get(f"/api/stats?range={r}").json()
    for u in snap["settings"]["units"]:
        u["host"] = f"192.168.4.{40 + u['id']}"
    snap["settings"]["sensibo_error"] = snap["settings"]["tapo_error"] = None
    for offset in range(0, 3):
        now = time.gmtime(time.time() + 36000)
        y, m = now.tm_year, now.tm_mon - offset
        if m < 1: y, m = y - 1, m + 12
        key = f"{y}-{m:02d}"
        snap["costs"][key] = c.get(f"/api/costs?month={key}").json()
    snap["current"] = list(snap["costs"])[0]
    for u in snap["dashboard"]["units"]:
        for r in ("hour", "day", "week", "month"):
            snap["history"][f"{u['id']}:{r}"] = c.get(f"/api/units/{u['id']}/history?range={r}").json()

css = (ROOT / "static/app.css").read_text()
for font in (ROOT / "static/fonts").glob("*.woff2"):
    data = base64.b64encode(font.read_bytes()).decode()
    css = css.replace(f"fonts/{font.name}", f"data:font/woff2;base64,{data}")
css += "\nbody{background:var(--bg)}"
page = f"""<title>Home Air</title>
<meta name="claude:viewport-fit-sides" content="cover">
<style>{css}</style>
<main id="app"></main>
<script>window.DEMO_NOTE="Demo with sample data. Nothing here touches a real AC.";window.SNAP={json.dumps(snap, separators=(",", ":")).replace("</", "<\\/")};</script>
<script>{(ROOT / "scripts/demo_mock.js").read_text()}</script>
<script>{(ROOT / "static/airflow.js").read_text()}</script>
<script>{(ROOT / "static/app.js").read_text()}</script>
"""
out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "dist/home-air-demo.html")
out.parent.mkdir(exist_ok=True, parents=True)
out.write_text(page)
print(out, len(page) // 1024, "KB")
