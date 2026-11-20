# Home Air

Controls and tracks your Mitsubishi Heavy Industries ACs on one dashboard, with costs, history, schedules and alerts. It runs on your NAS and talks directly to each AC's WF-RAC Wi-Fi module over your home network.

Try it first with simulated ACs: `DEMO=1 uvicorn app.main:app_from_env --factory --port 8765`

## Before you start

- **NAS:** Your Synology must support Container Manager (mostly Plus models and some others). If it doesn't, any always-on PC or Raspberry Pi with Docker works the same way.
- **Network:** The NAS must be able to reach the ACs. If the NAS's wired network and your Wi-Fi are on different subnets, fix that first, because it's the most likely thing to stop this working.
- **ACs:** In the Deco app, reserve a fixed IP address for each AC and for the NAS. If an AC's address changes, the app loses it.

## Install on Synology

1. Install **Container Manager** from Package Center.
2. In File Station, copy this folder to `docker/home-air`.
3. Copy `.env.example` to `.env` and set `APP_PASSWORD`.
4. In Container Manager, go to **Project > Create**, name it `home-air`, choose the `docker/home-air` folder, and let it use the existing `docker-compose.yml`.
5. When it's running, open `http://<NAS address>:8765` and sign in.

## Set it up

1. Go to **Setup > Electricity rate** and enter your usage rate from your power bill. Costs use an example 33c/kWh until you do.
2. Under **Your ACs**, tap **Find ACs**, then add each one with its room name. Each AC allows four paired apps, and this one uses a slot. If an AC is full, remove an old phone in Smart M-Air.
3. Confirm each room's temperature and on/off state match Smart M-Air, then test one command.

## Add more ACs later

Go to **Setup > Your ACs**, tap **Find ACs**, or enter an IP address and room name. The new room then appears on Home, Stats, Costs and Maintenance. Each room is one Mitsubishi Heavy WF-RAC unit, so other brands need extra work.

## Keep humidity from your Sensibo pod (optional)

1. Get an API key at `home.sensibo.com/me/api` and save it in **Setup**.
2. Link the pod to Main Bedroom.
3. **In the Sensibo app, turn off Climate React, Optimus, schedules, timers and geofencing.** Otherwise Sensibo can still send commands to the AC and fight this app.
4. Cancel Sensibo Plus once you're happy. The free API is enough for humidity. Check your renewal date first.

Without the pod, the app still works, but you lose humidity readings and humidity rules. A cheap replacement sensor would need a small addition to the app.

## Add your Tapo sensor (optional)

1. Your sensor needs to be paired to a Tapo hub, such as an H100. Give the hub a fixed IP address in the Deco app.
2. In **Setup > Tapo sensors**, enter the hub's IP address and your Tapo email and password. They are stored on your NAS and are never shown again by the app.
3. If it can't connect, turn on **Third-Party Compatibility** in the Tapo app (Me > Tapo Lab, if your version shows it).
4. Choose the sensor for Office. Its temperature then replaces the AC's reading across the app.

## Use it on your phone and away from home

- **At home:** Open the address in Chrome and choose **Add to Home screen**.
- **Away from home:** Install **Tailscale** on the NAS and your phone. Do not forward port 8765 on your router.
- **Full app install:** Android only allows a proper install over HTTPS. `tailscale serve` provides that, and also means the app shell loads offline.

## Maintenance

Each new AC gets filter, outdoor unit and service reminders. Open **Maintenance** from Home, set when each was last done, and adjust the intervals to suit your manual. The ACs don't report filter condition, so reminders use time and the run hours the app records.

## What to expect

- **Commands can take 10–20 seconds.** The modules are slow, and the app shows "Sending to the AC".
- **Each command locks out other apps for 60 seconds**, including Smart M-Air. If Smart M-Air was used first, this app waits for its lock and then sends.
- **Remote control changes** are picked up within about a minute and logged as outside changes. Costs still count.
- **Costs are close approximations.** Units report 0.25 kWh steps, losing about 0.125 kWh per run on average. The daily supply charge isn't included.
- **Sensibo history doesn't carry over.** Tracking starts when each AC is added.
- **This depends on unofficial community code** (`pywfrac`). A firmware update could break it, and Smart M-Air remains your fallback. Avoid module firmware updates unless you need them.

## Automatic updates

A Task Scheduler task runs `update.sh` every 10 minutes. When a new version is pushed to GitHub, it downloads it, rebuilds and restarts Home Air. Your `.env` and app data are kept. Results go to `update-log.txt`.

## Back up and update

- All data lives in the `home-air-data` Docker volume. Include Docker volumes in your NAS backup.
- To update, replace the files and rebuild the project in Container Manager.

## Develop

`pip install -r requirements.txt pytest httpx`, then `pytest`. `python scripts/build_demo.py` rebuilds the standalone demo page.
