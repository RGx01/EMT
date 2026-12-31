# EMT — Energy Meter Tracker

[![Release](https://img.shields.io/badge/dynamic/yaml?url=https%3A%2F%2Fraw.githubusercontent.com%2FRGx01%2FEMT%2Fmain%2Fconfig.yaml&query=%24.version&label=release&prefix=v&color=green)](https://github.com/RGx01/EMT/releases)
[![Licence: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/licence-PolyForm%20Noncommercial-blue)](LICENSE)
![aarch64](https://img.shields.io/badge/aarch64-yes-green)
![amd64](https://img.shields.io/badge/amd64-yes-green)

A Home Assistant add-on for **Octopus Energy** and **EDF** accounts: each half-hour's electricity cost,
your devices (a car, a battery, a heat pump) split out of the meter, smart charging on Intelligent
Octopus Go (and its 6-hour cap) and EDF GoElectric, and your history settled against your supplier's own
bill. EDF is newer here, and still being tested: see [Octopus and EDF](#octopus-and-edf).

> **Want the next version early?** Betas come from [EMT_beta](https://github.com/RGx01/EMT_beta), a
> separate add-on, **EMT (beta)** — see [BETA.md](BETA.md). This repository carries releases only.

EMT is the successor to [Energy Meter Tracker v4](https://github.com/RGx01/energy-meter-tracker-addon).
It is a **new add-on with its own slug** (`emt`), not an upgrade: it installs beside v4, runs beside
it for as long as you like, and can bring v4's history across from a v4 backup.

**▶ [Watch the video](https://streamable.com/q39hz3)**: EMT set up from scratch on a real install, and a
tour of what it shows.

| | |
|---|---|
| ![The bill for a billing period](docs/screenshots/charts-billing.webp) | ![Usage Stats: each device's import, month by month](docs/screenshots/usage-devices.webp) |
| ![The net energy heatmap, a half-hour a cell](docs/screenshots/charts-heatmap.webp) | ![The running total, a year a turn of the spiral](docs/screenshots/running-total-spiral.webp) |

*A made-up household — `.build/demo_db.py`.*

## Requirements

- **Home Assistant OS or Supervised** (the add-on), or **any Docker host** beside a Home Assistant
  (see [Standalone Docker](#standalone-docker)).
- **A 64-bit machine** — `aarch64` (a Raspberry Pi on a 64-bit OS) or `amd64`. 32-bit is not built.
- **Somewhere for your readings to come from**, one of:
  - a **local meter reader** (a CAD, such as a Hildebrand Glow) giving cumulative import and
    export kWh in Home Assistant — with Octopus's or EDF's settled figures on top, or with your
    own rate sensors and no supplier at all;
  - **your supplier only**, Octopus or EDF — its settled half-hours (a day or two behind). On Octopus, an
    **Octopus Home Mini** adds near-real-time readings if you have one.

  Octopus needs your account's API key (your account page on the Octopus site); EDF needs the email and
  password you use on EDF's website. With any other supplier, EMT prices from Home Assistant rate and
  standing-charge sensors.
- **Optional:** a device's cumulative kWh sensor for each device to split out (an EV charger, a
  battery, a heat pump), power sensors for the live gauges, and your postcode's first part for carbon.

### Octopus and EDF

EDF runs on the same platform as Octopus, so most of EMT works the same on both: settled half-hours and
what each one cost, your tariffs and their rates, export, your charger's smart charging, PDF bills, and
the credits on your bill. EDF's support is newer and has been tried on few accounts, so if a figure doesn't
match your EDF bill, please [say so](https://github.com/RGx01/EMT/issues). What differs:

| | Octopus Energy | EDF |
|---|---|---|
| Signing in | an API key | your email and password: EDF changes its API keys without warning |
| Intelligent tariff | Intelligent Octopus Go, with the 6-hour cap if your agreement has one | GoElectric; no cap |
| Near-real-time readings | an Octopus Home Mini, or a local meter reader | a local meter reader |
| Events and points | Octopus's events joined, and Octopoints | not available |

If EDF refuses the login, after a password change for example, EMT stops trying, so it can't lock your
account, and asks for the password on every page. An EDF password or an Octopus API key is never in a
support file.

### Hardware

EMT runs comfortably on a **Raspberry Pi 4**, and is tested there from an SD card. Two things are
slower on an SD card: restoring a backup (a v4 history of a couple of years takes a few minutes), and
the first minute after a restore or an update, when pages can pause for a few seconds while the
database settles. An SSD, or any x86 box, avoids both. The database is about 80–100 MB for two to
three years of half-hours with a few devices; keep a few times that free for backups.

## Install

### Home Assistant OS / Supervised

[![Add this repository to your Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FRGx01%2FEMT)

1. Add this repository — the button above, or **Settings → Add-ons → Add-on store → ⋮ →
   Repositories** and `https://github.com/RGx01/EMT`.
2. Install **EMT — Energy Meter Tracker**, start it, and open it from the sidebar (**EMT**).
3. The welcome page offers two ways in: **Set up a new account** (from scratch), or **Restore from
   an Energy Meter Tracker backup** (a v4 backup's `.zip`, or its `blocks.db`).

EMT's page is also published on **port 8098**. Opened there, it asks you to **sign in with Home
Assistant** (administrators only). See [SECURITY.md](SECURITY.md); turn the port off in the add-on's
**Network** settings if you only use the sidebar.

### Standalone Docker

Without the Supervisor (Home Assistant Container, or any Docker host), build EMT from this repository
with `Dockerfile.standalone`. It needs your Home Assistant's address and a **long-lived access token**
(your Home Assistant profile → **Security → Long-lived access tokens → Create token**).

```bash
git clone https://github.com/RGx01/EMT.git
mkdir -p ~/emt-data
```

Then, in your `docker-compose.yml`:

```yaml
services:
  emt:
    build:
      context: ./EMT
      dockerfile: Dockerfile.standalone
    container_name: emt
    restart: unless-stopped
    ports:
      - "8098:8099"                     # host:container — change the first to move it
    environment:
      - HA_URL=http://homeassistant:8123   # your Home Assistant, by name or address
      - HA_TOKEN=your_long_lived_access_token
      # - HA_PUBLIC_URL=http://192.168.1.20:8123   # only if Home Assistant is on another machine (sign-in)
      # - EMT_DIRECT_LOGIN=off                     # no sign-in at all: anyone who can reach the port gets in
      - LOG_LEVEL=info
    volumes:
      - ~/emt-data:/data/energy_meter_tracker
```

```bash
docker compose up -d --build emt
```

Open `http://<host>:8098`. EMT listens on 8099 inside its container and is published on 8098, as the
add-on is, so it never collides with v4 (published on 8099). The volume is essential — without it your data goes with the container.
In standalone mode the backups are kept inside it, in `backup/`, and the log in `addon.log`.

**To update:** `git pull` in your clone, then `docker compose up -d --build emt`. The volume, and with
it your data, is kept.

**Signing in.** EMT asks you to sign in with Home Assistant, on Home Assistant's own page, and lets in
administrators only. Your browser is sent to the machine you opened EMT at, on `HA_URL`'s port (8123), so
with Home Assistant and EMT on one machine there is nothing to set, whatever name `HA_URL` uses. If Home
Assistant is on another machine, or your browser reaches it at another port or over `https`, set
`HA_PUBLIC_URL` to the address you open it at. `HA_URL` is only how EMT itself reaches Home Assistant. If
you can't sign in at all, `EMT_DIRECT_LOGIN=off` in `environment:` turns the sign-in off (then
`docker compose up -d emt`; no rebuild); anyone who can reach the port can then use every tool.

**In Home Assistant's sidebar:** Settings → Dashboards → **Add dashboard → Webpage**, with the URL
`http://<host>:8098`. (The sidebar's own add-on panel is the Supervisor's, so standalone has none.)
**Use the same address for EMT as you open Home Assistant at** — both by IP address, or both by name.
A browser keeps EMT's sign-in inside Home Assistant's page only when they match; otherwise EMT says so
and offers to open in a tab of its own.

## Coming from v4

1. Keep v4 running — EMT never touches it.
2. In v4, take a backup (its Data Management page). EMT needs one from **v4 4.5.23 or later**; an
   older one is refused with the reason. Update v4 while Home Assistant's add-on store still offers
   4.5.23 or later; if it doesn't, EMT can bring back about two years of your history from Octopus
   instead (**Data Management → History → Import history from Octopus**).
3. Install EMT and choose **Restore from an Energy Meter Tracker backup** on its welcome page. EMT
   checks the backup before anything is written, then brings the history across.
4. Run both for as long as you like and compare. When you're happy, stop v4.

The two don't collide: v4's slug is `energy_meter_tracker` and its port 8099; EMT's are `emt` and 8098 —
as an add-on or in standalone Docker.
Each keeps its own backups folder in `/share`.

## Updating

Updates arrive in Home Assistant's add-on store like any other add-on's. Before a new version first
starts, EMT copies its database aside, so you can go back to it if an update goes wrong. A release that changes
something you rely on says so under **⚠️ Breaking** in the [changelog](CHANGELOG.md).

EMT uses CalVer, as Home Assistant does: `YYYY.M.PATCH` — `2026.12.0` is the first release, in
December 2026, `2026.12.1` the next. A beta is `-b1`, `-b2`, … on the version it leads to (`2027.1.0-b1`), and
comes from [EMT_beta](https://github.com/RGx01/EMT_beta), never this repository.

## More than one property

One EMT tracks one property on one supplier account. For a second — a rental, a second home, another
Octopus or EDF account — run a second EMT. Each keeps its own database and backups; give each a different
**site name** so their pages and backups are told apart.

- **Docker (simplest):** a second service with its **own volume** and its **own host port**, and
  `EMT_INSTANCE_NAME=Rental` to label its footer:

  ```yaml
    emt-rental:
      build: { context: ./EMT, dockerfile: Dockerfile.standalone }
      restart: unless-stopped
      ports: ["8100:8099"]
      environment:
        - HA_URL=http://homeassistant:8123
        - HA_TOKEN=your_long_lived_access_token
        - EMT_INSTANCE_NAME=Rental
      volumes:
        - ~/emt-data-rental:/data/energy_meter_tracker   # never share a volume
  ```

- **Home Assistant OS / Supervised (advanced, unofficial):** Home Assistant installs an add-on once
  per repository, but treats a different spelling of the same repository as a second one. Add this
  repository again as `https://github.com/RGx01/EMT.git` (with `.git`), install the second copy, and
  **before starting it** set its host port in **Network** to a free one (8100, say) — both copies ask
  for 8098. Set its **instance name** in **Configuration** to label its footer. It updates from the
  store like the first.

  Two instances on one supplier account each poll the supplier separately: that is twice the requests on the
  account's rate limit.

## Help and support

- **In the app:** the **?** beside each page's title opens its help.
- **Something wrong?** Open an [issue](https://github.com/RGx01/EMT/issues). A **support file** (Data
  Management → Backup & restore) holds what is usually needed, with your meter and account details and
  site name replaced by placeholders. An issue is public, so anyone can download it; if you'd rather
  not post yours, say so in the issue.
- **A security problem?** See [SECURITY.md](SECURITY.md) — please don't open a public issue.

## For developers

| Document | What it covers |
|---|---|
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Branches, running the tests, testing a branch on another machine |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | What a change must carry |
| [docs/ROADMAP.md](docs/ROADMAP.md) | What is open, in progress and done |
| [docs/reference/](docs/reference/README.md) | How EMT works today: how it's built, pricing and settlement, Data Management, the v4 import, the API |
| [docs/history/](docs/history/) | Why: the design records and the roadmap's history |
| [docs/design/EMT-v5_import_spec.md](docs/design/EMT-v5_import_spec.md) | How a v4 database is brought across |

Run the suite with `bash run_tests.sh` at the repository root (each test file in its own process).

## Disclaimer

EMT is for information. It prices your half-hours from your tariff and, where Octopus or EDF gives them, from
your supplier's own settled figures — but your bill is your supplier's. Don't use EMT's figures for a billing
dispute or formal energy accounting.

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE). Use EMT, change it and share it for any noncommercial
purpose — at home, or in a charity, school or public body. Using it to make money — selling it,
building it into a product, or running it as a paid service — needs permission: for that, open an
[issue](https://github.com/RGx01/EMT/issues).

Until 2 Nov 2026 this repository carried v4's Business Source License 1.1.
