# To-Let

Rental homes in Bengaluru (pilot: **HSR Layout**), straight from the owner: every home shown was
confirmed free by its owner in the last 7 days, with the full cost to move in up front, brokers
always marked with their fee, and the owner's number only after a phone code. Rent and lease (bhogya).

**Start here:** [Run it on your laptop](#run-it-on-your-laptop-copy-paste-no-passwords) (copy-paste, no
passwords) · [What is in this version](#what-is-in-this-version-december-2026) · then open
**http://localhost:8000/demo/** and follow the one blue button.

## Folder layout

| Path | What it is |
|---|---|
| `docs/` | **Local only — not in git** (Tejas's decision): the project brain (context, plan, session logs, the session prompt, data model, simplicity standard, copy deck, screen designs, ADRs). Links to `docs/` below work only on Tejas's laptop. The app and its tests run without it; `check_docs.py`, `check_copy_deck.py`, `render_designs.py` and the browser tests need it |
| `local/` | **Local only — not in git:** personal tools and their output |
| `backend/` | Django code: apps in `backend/apps/`, settings in `backend/config/`, tests next to the code |
| `scripts/` | Small helpers that run on your laptop (`make_env.py`, `check_docs.py`, `check_copy_deck.py`, `render_designs.py`) |
| `.github/workflows/` | CI: GitHub Actions checks every push and pull request (see "CI" below) |
| `docker-compose.yml` | Local stack: `web` (Django), `db` (PostgreSQL + PostGIS), `storage` (RustFS, S3-compatible) |
| `.env.example` | Template for your own `.env` (never commit `.env`) |

## Run it on your laptop (copy-paste, no passwords)

**You need two things, nothing else** (no `.env`, no API keys, no passwords for the app):

1. **Git**: https://git-scm.com/downloads
2. **Docker Desktop**: https://www.docker.com/products/docker-desktop/ . Open it and wait until it says
   *Engine running*. Give it at least 4 GB of memory (Settings → Resources) and keep ~10 GB of disk free.

**Then copy-paste these three lines** (the same on Windows PowerShell, Mac and Linux):

```bash
git clone https://github.com/Dwelics/to-let.git
cd to-let
docker compose up -d --build --wait
```

- The repository is private: `git clone` may open GitHub's sign-in in your browser. Use your own GitHub
  account; the owner must have invited it first. That is the only sign-in. The app itself never asks
  for a password.
- The first start downloads and builds everything and draws 25 sample homes: about 5 to 15 minutes.
  The sample videos keep being drawn in the background for a few more minutes. Next starts take seconds.
- It worked when the last line ends with every service *Healthy*, and http://localhost:8000/healthz
  says `{"status": "ok"}`.

**Now open http://localhost:8000/demo/ (Try To-Let)** and follow the one blue button: the whole story in
5 steps, about 5 minutes, with a small house as your guide:

1. **Find a home**: swipe homes like reels, open one, call its owner. Type any 10-digit mobile number
   (for example 80000 12345): no SMS is sent, the 6-digit code shows on the screen.
2. **Post a home you saw**: one question per screen, tap the rent and the deposit, add the sample video
   and the board photo with one tap each, send.
3. **Say yes as the owner**: the owner's phone opens on your screen (it looks like WhatsApp). Tap
   *Yes, show it*.
4. **Check it as our team**: one tap signs you in as the reviewer, then *Show to seekers*.
5. **See it on To-Let**: the home is live, and the owner hears it on WhatsApp.

Everything in this demo is a sample: drawn homes, made-up numbers, and nobody ever gets a real SMS or
WhatsApp message. The yellow strip at the top of every page leads back to the tour.

| To do this | Type this (in the `to-let` folder) |
|---|---|
| Stop it (keeps the data) | `docker compose down` |
| Start it again | `docker compose up -d --wait` |
| Get the newest version | `git pull` then `docker compose up -d --build --wait` |
| Start fresh (deletes all local data) | `docker compose down -v` then `docker compose up -d --build --wait` |
| Use another port when 8000 is taken (PowerShell) | `$env:WEB_HOST_PORT=8080; docker compose up -d --build --wait` → http://localhost:8080/demo/ |
| Use another port when 8000 is taken (Mac/Linux) | `WEB_HOST_PORT=8080 docker compose up -d --build --wait` → http://localhost:8080/demo/ |
| See what went wrong | `docker compose ps` and `docker compose logs web --tail 50` |

Ports it uses on your laptop: 8000 (the website), 5432 (the database), 9000 and 9001 (photo and video
storage). Each can move the same way: `DB_HOST_PORT`, `STORAGE_API_HOST_PORT`, `STORAGE_CONSOLE_HOST_PORT`.

## What is in this version (December 2026)

**The idea in one line:** homes anywhere in India to rent or buy, straight from the owner,
shown only after the owner says yes, asked every week if they are still available, with the full cost up
front. A website first; a phone app can come later from the same server.

**How a home gets on To-Let:**

```
A To-Let board on a gate
  → anyone posts it: the owner, the tenant who is leaving, or a neighbour (one video, a few taps)
  → To-Let asks the owner on WhatsApp, on the number from the board (only that number can say yes)
  → 7 automatic checks (copied photos, a broker's number on many homes, a bait rent, a duplicate, ...)
  → nothing odd: it shows at once · anything odd: a person from our team checks it first
  → live: people swipe it like a reel and call the owner after a phone code
  → every week the owner is asked on WhatsApp: still free? (Rented out: it comes down the same day;
    no answer for 7 days: it hides by itself; a new rent: the owner taps "Call me" and our team changes
    it, and every change is recorded with who and when)
```

**New in this version (Session 029, D-68 and D-69, the founder's points):**

- **Any place in India:** type a city, an area or a pincode anywhere in India (about 24,000 places from
  OpenStreetMap, plus 2,142 detailed areas of Bengaluru with their PIN codes). A place with homes shows
  them, nearest first, and each card says how far; a place with none says "No homes in Mumbai yet" and
  offers "Tell me when one comes". Old names work too (Bombay, Madras, Gurgaon). **Near me** works
  anywhere. Popular cities sit beside the search, like the big property websites. The demo has homes in
  Bengaluru, Mysuru, Pune and Hyderabad; search Mumbai or a pincode like 400053 to see the "none yet"
  page.
- **Post a home anywhere in India:** "I am at the home" shows the area found from the phone, or type
  the city, area or pincode; the home's pincode (optional) makes pincode searches find it; the house
  number is optional and only our team sees it. Before Send, **a full report
  with Change** on every answer. Send answers at once: the video and the photos are made in the
  background and the page looks every 3 seconds, so a home with nothing odd is **live in seconds**, and
  the owner gets "your home is live" on WhatsApp (needs Meta's approval of the message).
- **Buy and sell:** flats, houses, villas and plots for sale, prices in lakh and crore.
- **Chat:** a home's "Chat on WhatsApp", then three questions already typed (is it still free, the rent,
  a visit); **Chats** in the top bar lists the owners you asked.
- **Views with an eye** on every home and on the owner's page (one visit a day per person; robots and
  link previews do not count). **Premium:** a home shown first, always marked Featured; the owner asks
  on WhatsApp and staff switch it on after the payment (Listings → "Premium").
- **Day or night:** the sun/moon button in the top bar. **No more Kannada flash:** browsers no longer
  translate our pages by themselves; our own English/Kannada switch works in one tap. The top bar lost
  "Around HSR Layout"; the page's foot is one quiet line.

**Earlier in December:**

- **A calm night look on every screen** people use: night blue, glass cards, round buttons, far fewer
  words, and the same patterns as the apps everyone already knows (homes as reels like Instagram, the
  owner's yes like a WhatsApp chat). Violet means go on, green means call or done, warm yellow marks the
  demo. Every screen still passes the readability checks (text size, tap size, contrast) in English and
  Kannada.
- **A small happy house guides you** through Try To-Let and Post a home, with a few words on each step,
  and cheers when a home goes live.
- **Post a home is one question per screen**, like a quiz (Back, swipe, and simple choices move on by
  themselves). The rent: tap one of the usual amounts for that size in that area (from the homes shown
  now; our estimate until there are enough). The deposit: tap 2, 3, 5, 6 or 10 months, already worked
  out from the rent. Typing still works for any other amount.
- **Watch (the reels)**: nothing covers the top buttons any more; the demo videos carry their DEMO mark
  below them.
- **The owner's demo phone** looks like WhatsApp in dark mode; the reviewer's screen has the same night
  look. The field team's app stays light on purpose: they use it on the street, in bright sun.
- **A tidy demo**: homes posted during the tour come down after 12 hours, so the feed never fills with
  copies of the sample home.

**Where things are in the code:** the places in `backend/apps/geo/areas.py`,
`backend/apps/geo/data/bengaluru-areas.json` and `backend/apps/geo/data/india/<state>.json` (made by
`scripts/fetch_osm_areas.py` and `scripts/fetch_osm_india.py`, loaded by `manage.py load_areas`, which
every start runs once per new file); the search in `backend/apps/geo/geocoding.py`; the place box in
`backend/apps/seeker/templates/seeker/parts/where.html` + `static/seeker/area-pick.js`; views in
`backend/apps/seeker/seen.py`; Premium in `Listing.featured_until`; the look in `backend/apps/seeker/static/seeker/theme.css`, the guide in
`backend/apps/seeker/templates/seeker/parts/buddy.html`, the tour in `backend/apps/demo/`, Post a home
in `backend/apps/posting/` (the amounts to tap: `hints.py`; the slides: `static/posting/post.js`), the
reels in `backend/apps/seeker/` (`watch.html`, `reels.js`).

## Open every screen (who uses what)

| Who | Open | Sign in on a laptop |
|---|---|---|
| **Home seeker** | http://localhost:8000/ (Watch), `/find/` (search), `/homes/` (list), `/homes/map/`, `/saved/`, `/me/` | nothing to browse; the phone code only before an owner's number (shown on screen in demo mode) |
| **Owner, tenant or neighbour** (posts a home with one video) | http://localhost:8000/post/ | the phone code (shown on screen in demo mode) |
| **Owner** (our team calls them) | http://localhost:8000/list-your-home/ | none |
| **The owner's WhatsApp** (demo mode only) | http://localhost:8000/demo/phone/ | none: a demo owner's phone |
| **Field team** (adds homes from To-Let boards; works offline) | http://localhost:8000/team/ | `/demo/` → "Sign in as the field team" |
| **Reviewer** (checks each home before seekers see it) | http://localhost:8000/review/ | `/demo/` → "Sign in as the reviewer" |
| **Back office** (queues: reports, owners to call, homes to confirm; the pilot's numbers) | http://localhost:8000/admin/ | `/demo/` → "Sign in to the back office" |
| Stored photos and videos | http://localhost:9001/rustfs/console/ | the dev-only storage keys in `docker-compose.yml` (or your `.env`'s) |

Real staff passwords exist only where demo mode is off (a production server): there `createsuperuser` makes the
first account, which then adds the others in the back office (Users → Add user, a role group). Ten wrong
passwords in a row lock a name for an hour on all three staff screens. Stop everything: `docker compose down`
(keeps your data; add `-v` only to wipe it).

## Put it on a server

`scripts/deploy/README.md`: any Linux server with Docker, `python3 scripts/deploy/setup.py` (asks the domain
and the mode, writes random secrets), then `docker compose -f scripts/deploy/compose.yml up -d --build --wait`.
Caddy gets the HTTPS certificate by itself; a demo needs only the server's IP (`<ip>.sslip.io`).

### After pulling new code (every time)

```powershell
python scripts/make_env.py --update        # only if you keep your own .env: adds NEW settings (keeps your values)
docker compose up -d --build --wait        # rebuilds and applies new database migrations
docker compose exec web pytest             # everything should pass
```

### Pre-commit (once per laptop)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install pre-commit==4.7.0
.venv\Scripts\pre-commit install
```

After this, every `git commit` runs ruff (lint + format) and checks for secrets, `.env` files,
big files and whitespace. To run every check by hand: `.venv\Scripts\python -m pre_commit run --all-files`.
(On Windows, use `python -m pre_commit` like this. On 2026-11-04, the `pre-commit.exe` launcher
failed to build the ruff environment, while `python -m pre_commit` worked. The git hook already uses it.)

## Daily commands

| Task | Command |
|---|---|
| Start everything | `docker compose up -d --build --wait` |
| Stop (keeps your data) | `docker compose down` |
| Follow the Django logs | `docker compose logs -f web` |
| Follow the background jobs (and dev messages) | `docker compose logs -f worker` |
| Restart the worker after changing a `tasks.py` (it does not reload by itself) | `docker compose restart worker` |
| Run the tests | `docker compose exec web pytest` |
| Lint + format check | `docker compose exec web ruff check .` then `docker compose exec web ruff format --check .` |
| Auto-fix lint + format | `docker compose exec web ruff check --fix .` then `docker compose exec web ruff format .` |
| New migration after a model change | `docker compose exec web python manage.py makemigrations` |
| Admin login for http://localhost:8000/admin/ | `docker compose exec web python manage.py createsuperuser` |
| Django shell | `docker compose exec web python manage.py shell` |
| Database shell | `docker compose exec db psql -U tolet -d tolet` |
| Storage console | http://localhost:9001/rustfs/console/ (login = `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` from your `.env`) |
| Branch coverage of the listing lifecycle (target ≥95%) | `docker compose exec web sh -c "coverage run --branch -m pytest -q apps/listings && coverage report -m --include=apps/listings/lifecycle.py"` |
| Check the docs agree with each other and the code | `python scripts/check_docs.py` |
| See dev login codes (OTP) | `docker compose logs web --tail 20` (lines start with `DEV ONLY - login code`) |
| Delete old login records now (the worker does it nightly) | `docker compose exec web python manage.py purge_auth_records` |
| Process uploaded clips now (the worker does it every minute) | `docker compose exec web python manage.py process_media` |
| Load or refresh the HSR locality shapes (safe to re-run; `--dry-run` only checks) | `docker compose exec web python manage.py load_localities` |
| Download the OSM locality shapes again (on the laptop, needs internet) | `python scripts/fetch_osm_localities.py` |
| Wipe ALL local data (database + files) | `docker compose down -v` (cannot be undone) |

## Background jobs (P3-I08)

The `worker` service (same image as `web`) runs the background jobs with Procrastinate on our own
PostgreSQL (`docs/adr/0008-background-jobs-outbox.md`):

| Job | When (India time) | What |
|---|---|---|
| Process media | every minute | clips → 720p, retries, abandoned uploads |
| Send messages | every minute | the outbox: each message once, never between 9 pm and 8 am |
| Freshness timers | every hour | 7 days without the owner's answer → "needs a fresh answer"; 21 days → stopped |
| Posted homes | every minute | posts whose video is ready: photos from the video, the checks, shown or to a person; owners reminded once (2 days); unanswered shared homes closed (7 days) |
| Clean-ups | 03:15–03:35 nightly | old login records, finished messages (90 days), finished job rows (7 days) |

- Messages go through `apps/outbox` (WhatsApp/SMS later). In dev the console sender writes them to `docker compose logs worker` with the number masked; production refuses it until a real provider is set (`OUTBOX_SENDER_BACKEND`).
- The worker starts after `web` has applied the migrations. Jobs live in each app's `tasks.py`.

## Listing states

A listing's states (draft → review → published → paused / expired → rented / removed) change
**only** through `backend/apps/listings/lifecycle.py`, which also writes the history
(`AvailabilityEvent`, `AuditLog`; the database refuses edits to both). The admin shows the states
read-only. Rules, timers and the 10 example scenarios: `docs/lifecycle-v1.md`.

## Photos and videos (media)

Rules and reasons: `docs/adr/0004-media-pipeline.md`. In short:
- The phone or browser asks `POST /api/v1/listings/<id>/media` for an upload link, PUTs the file straight
  to storage (RustFS on `http://localhost:9000` in dev), then calls `POST /api/v1/media/<id>/finish`.
- Photos are ready at once: WebP copies **without any metadata** (no GPS, no camera details). The camera's
  GPS point is kept **encrypted**, only to compare with the map pin.
- Clips become 720p H.264 **without audio or metadata** when `process_media` runs (command above).
- The To-Let board photo is **staff only** (it shows the owner's number). Staff need the owner's
  `media_capture` consent before photos/videos of the home.
- **Voice notes** (P3-I14) are our team's own words about a home, **staff only and never public**.
  They are ready at once: a private AAC copy (`voice.m4a`, no metadata) that every browser plays.
  Reviewers listen through a logged link on the listing's page in the ops console ("listen").
- The first build after Session 006 adds ffmpeg to the image (about 450 MB more, a few minutes once).

## Ops console (staff only)

`http://localhost:8000/admin/` is our team's **back office** (`docs/adr/0006-ops-console.md`). Seekers and owners never see it.

**Simple enough for anyone (D-34).** Every screen for seekers, owners and field staff follows the simplicity standard in `docs/plan.md` §10. Screenshots of this console, kept as examples to avoid on user screens, are in `docs/screens/p3-i07-ops-console/`.

**Roles** are groups defined in code (`backend/apps/ops/roles.py`):
- Field team;
- Reviewer;
- Ops admin.

Give a teammate a role by ticking the group on their user page. Superusers can do everything.

**Phones, exact addresses and map pins are hidden.** Click **Show** to see one; every Show is in the audit log (ops admin: Core → Audit logs).

**A phone number locked after 100 wrong login codes in a row** (P3-I12): when someone calls, an ops admin opens Accounts → Phone login locks, types the caller's number in the search box, ticks the row and picks **Unlock the login of the selected numbers**. The lock and the unlock are in the audit log.

**A listing's page has a "Review and status" panel.** Its buttons call `apps/listings/lifecycle.py`, which checks your role and writes the history.

## Words and screen designs (D-34)

- **Every word users see** lives in `docs/copy-deck-v1.md`, in English + Kannada.
  - Screens show `error.<code>` from it, never the API's English `detail`.
  - Check it with `python scripts/check_copy_deck.py`. `scripts/check_docs.py` runs it too.
- **The rules** (sizes, colours, icons, banned words, Kannada and number formats, voice): `docs/simplicity-standard-v1.md`.
- **The screen designs** (53 screens, 5 flows, English + Kannada) are in `docs/screens/designs/`. Start with its `README.md`.
  - They are drawn from the copy deck and checked automatically.
  - To redraw after a change (one-time venv; uses the Edge you have):

```powershell
python -m venv .venv-design
.venv-design\Scripts\python -m pip install playwright==1.64.1 pillow
.venv-design\Scripts\python scripts\render_designs.py
```

## The team's phone app (P3-I10)

**Open:** http://localhost:8000/team/ (on this laptop). It works offline; drafts and photos stay on the phone until they are sent (`docs/adr/0007-field-capture-app.md`).
- **Sign in:** a staff account with the **Field team** role, its staff password. (Make one in the ops console: Users → add, tick *Staff status* and the *Field team* group. That writes to your dev DB.)
- **What it is:** plain JavaScript in `backend/apps/capture/static/team/`, no build step. Words come from the copy deck (`copy.generated.js`), icons from `icons.js`.
- **After changing the copy deck:** `python scripts\check_copy_deck.py --write` rewrites the app's words (the deck check fails while they are stale).
- **Icons:** `python scripts\fetch_team_icons.py` (internet; only the icons listed in that script).
- **Voice notes (F1-19):** hold the round mic to speak, let go to stop (at most 2 minutes). The mic
  shows only where the browser can record: `localhost` or HTTPS. The browser asks for the
  microphone the first time.
- **The street map (F1-03):** OpenStreetMap tiles (`TEAM_MAP_TILES` in `.env`; empty = no map),
  drawn by Leaflet 1.9.4 (vendored: `python scripts\fetch_leaflet.py` downloads it and checks its
  hash). "Move the pin" lets you drag the map under the pin. OSM's tiles are for light use only:
  keep the credit on the map, never cache tiles for offline use (ADR-0007 §5c).
- **The browser test** (Edge at phone size, faked location, a fake microphone, map tiles answered inside the browser, offline in the middle; temporary test DB + bucket, never `tolet`):

```powershell
.venv-design\Scripts\python scripts\e2e_team_app.py
.venv-design\Scripts\python scripts\e2e_team_app.py --shots   # + screenshots in docs\screens\p3-i10-team-app
```

- **On a real phone:** a phone needs HTTPS for its location and for working offline. See ADR-0007 §4 for the first real try (a temporary tunnel, or staging).

## The simple review screen (P3-I11)

**Open:** http://localhost:8000/review/ (on this laptop; a phone or a laptop both work). One home at a time, the oldest first: **Show to seekers**, **Send back** (a reason + a note) or **Reject**; rare actions under **More** (`docs/adr/0006-ops-console.md` §8).
- **Sign in:** a staff account with the **Reviewer** role (or Ops admin). The Field team role alone is refused. (Tick the *Reviewer* group on the person's page in the ops console. That writes to your dev DB.)
- **What it is:** plain JavaScript in `backend/apps/review/static/review/`, reusing the team app's parts and words (`static/team`); the review API is `/api/v1/review/…` (`docs/data-model-v1.md` §6). Every button goes through the lifecycle, so roles and the audit are the back office's.
- **Logged:** opening the board photo, playing a voice note and "Call the owner" (the number) each write an audit row.
- **The browser test** (Edge at phone size; 6 made-up homes with real photos, a video and a voice note in a temporary test DB + bucket, never `tolet`). Don't run it at the same time as pytest (both use pytest's temporary test database):

```powershell
.venv-design\Scripts\python scripts\e2e_review.py
.venv-design\Scripts\python scripts\e2e_review.py --shots   # + screenshots in docs\screens\p3-i11-review
```

## Post a home (ADR-0011)

Anyone signed in with the phone code can post a home from `/post/`: **I own it**, **I live there (moving
out)** or **I saw a To-Let board**. The basics (place, size, rent or lease), then one video walking through the
home (photos are cut from it) or 3+ photos, and for a neighbour the board's photo. Then:

- **The owner's own home** goes through the automatic checks at once and is shown when nothing looks wrong.
- **A shared home** (tenant, neighbour) waits for the owner's own yes: our WhatsApp question with three buttons,
  or "YES <code>" written from the owner's own number (the code from any other number never counts). One
  reminder after 2 days; closed after 7 without an answer. On a laptop, answer it on `/demo/phone/`.
- **The checks** (`backend/apps/posting/checks.py`): a photo already on another home, the owner's number on
  many homes, an unusual rent, a poster with strikes, the same home already open, a very short video, a blocked
  number. Any of these sends the home to the reviewer with the reasons; none shows it at once.
- **Strikes and rewards:** a home closed as fake gives strikes (2 = a person checks every post first, 3 = no
  more posts); a shared home that goes live gives its poster 3 extra owner numbers. The back office's
  **Posters** page can unblock a person (with a note, audited).

The timer (`posting.timers`, every minute in the worker) moves sent posts on, reminds owners and closes the
unanswered ones.

## The seeker website: search, a home's page, the owner's number (P4-I01, P4-I02, P4-I04, P4-I14)

**Search:** http://localhost:8000/find/ asks three things (rent or lease, how big, up to how much), then shows the homes that match at `/homes/` (a list) or `/homes/map/` (circles with counts, never the house); "More choices" adds deposit and who will live there. A search is a plain address (for example `/homes/?type=rent&bhk=2bhk&max=25000`), so it can be shared. With no match, the page offers the nearest searches that have homes.

**A home:** the start page (http://localhost:8000/) also lists up to 5 homes seekers may see today; each opens `/homes/<id>/`. A home shows only while a reviewer has shown it, the owner's answer is under 7 days old and (for a broker) the fee is known; any other address gets the same "not shown now" page.
- **What it is:** a page the server draws (`backend/apps/seeker/`, `docs/adr/0009-seeker-website.md`), with **no JavaScript**: the photos scroll by themselves, "What this means" opens in place, Help opens with `#help`. English and Kannada (the switch at the top is remembered).
- **Words:** only from the copy deck, through `backend/apps/core/copy.generated.json`. After changing the deck: `python scripts/check_copy_deck.py --write`.
- **Help's number:** `SEEKER_HELP_PHONE` in `.env` (else `TEAM_HELP_PHONE`; both empty = our hours only). Until the report flow (P4-I08) is built, Report opens Help.
- **Call / WhatsApp (P4-I04):** the buttons open `/homes/<id>/contact/`: your mobile number → a 6-digit code by SMS → the owner's number with the safety line, Call now and a pre-typed WhatsApp message. On this laptop the code is not sent: read it with `docker compose logs web --tail 20` ("DEV ONLY - login code"). Only the channels the owner said yes to; at most `SEEKER_NUMBERS_PER_DAY` (10) different homes a day per person; every number seen is logged (back office → **Contact reveals**, and the audit log `contact.reveal`).
- **"Tell me when one comes" (P4-I14):** on "No home matches right now" → your yes to a WhatsApp message (+ where you work, optional) → the same phone code → saved; `/my-searches/` lists them with **Stop**. Our team matches by hand: back office → **Saved searches** (ops admins), with how many shown homes match now.
- **The browser test** (Edge at phone size; 4 made-up homes in a temporary test DB + bucket, never `tolet`; every search screen and a home's page in both languages; then Lighthouse through `npx`, so Node is needed). Don't run it at the same time as pytest:

```powershell
.venv-design\Scripts\python scripts\e2e_seeker.py
.venv-design\Scripts\python scripts\e2e_seeker.py --shots   # + screenshots in docs\screens\p4-seeker
```

## Field capture API (team, P3-I13)

The team's phone app (P3-I10) talks to `/api/v1/team/…` (`docs/adr/0007-field-capture-app.md`):
- **Sign-in:** `POST /api/v1/team/signin` (staff name + password, CSRF-checked; 10 wrong passwords lock that name for an hour), `POST …/signout`, `GET …/me`, `GET …/areas` (our area shapes, for the pin step offline).
- **Who:** staff with the **Field team** role, logged in with their staff password (session cookie + CSRF).
- **A draft** is created by `PUT /api/v1/team/drafts/<uuid made on the phone>` once it has a pin, a size and a type. Sending the same answers again changes nothing.
- **Separate calls:** the owner's permissions (`…/consents`), the call's answer about when the home is free (`…/availability`), and Send (`…/submit`). Each is safe to repeat.
- **Answers carry codes** (`error`, `fields`, `missing`). Screens show the copy-deck words for them.
- The full table is in `docs/data-model-v1.md` §6.

## Places and location privacy

Rules and reasons: `docs/adr/0005-geo-location-masking.md`. In short:

- **The exact map pin (`Home.location`) is staff-only.**
  - The public sees `Home.public_point`: the centre of the ~500 m grid cell that holds the pin.
  - PostgreSQL computes it itself; nobody can write it.
  - Every pin is within 360 m of its public point.
- **Public search uses only the public point.** In code: `Listing.objects.confirmed_available()` followed by `.near(point, metres)`, `.inside(polygon)`, `.in_locality(locality)` or `.nearest_first(point)`.
- **HSR Layout and its 7 sectors** are OpenStreetMap data (© OpenStreetMap contributors, ODbL). See `backend/apps/geo/data/README.md`.
  - Load them once with `load_localities` (command above).
  - In the admin, a home's map pin must lie in its locality. A pin in another sector is refused, and the error names the right one.
  - Any public map must show "© OpenStreetMap contributors".

Try it (after `load_localities`):

```powershell
docker compose exec web python manage.py shell -c "from apps.geo.geocoding import get_geocoder; print([p.name for p in get_geocoder().search('hsr sec 2')])"
```

## Try the login API (dev)

Phone-OTP login, explained in `docs/adr/0003-phone-otp-auth.md`. In dev the code is not sent by SMS:
it is written to the `web` log. PowerShell (`curl` there is a different program, so use `Invoke-RestMethod`):

```powershell
$api = "http://localhost:8000/api/v1"
Invoke-RestMethod -Method Post "$api/auth/otp/request" -ContentType "application/json" -Body '{"phone": "98765 43210"}'
docker compose logs web --tail 5     # find: DEV ONLY - login code for +91 ••••••3210: 123456
$login = Invoke-RestMethod -Method Post "$api/auth/otp/verify" -ContentType "application/json" -Body '{"phone": "98765 43210", "code": "123456", "privacy_notice_version": "dev-draft-0"}'
Invoke-RestMethod "$api/me" -Headers @{ Authorization = "Bearer $($login.access_token)" }
```

Mac/Linux/Git Bash: `curl -s -X POST localhost:8000/api/v1/auth/otp/request -H 'Content-Type: application/json' -d '{"phone":"98765 43210"}'`
(same JSON bodies). All endpoints: `docs/data-model-v1.md` §6. Wrong codes, limits and errors return
`{"detail": "...", "error": "<code>"}`.

## CI (GitHub Actions)

Every push to `main` and every pull request runs `.github/workflows/ci.yml` on GitHub: it builds the same
Docker image, starts PostGIS and the storage from `docker-compose.yml` with throw-away secrets
(`scripts/make_env.py`), then runs ruff, `makemigrations --check` and the whole pytest suite. Results:
the repo's **Actions** tab. The browser tests and the doc checks need `docs/` (local only), so they stay
on the laptop. Cost: GitHub's free monthly allowance for private repos (it stops at the limit, never charges).

## Add or upgrade a Python package

1. Edit `backend/requirements.in` (runtime) or `backend/requirements-dev.in` (tests/lint). Use exact pins (`==`).
2. Regenerate the hash-locked files, then rebuild:

   ```powershell
   docker compose run --rm --no-deps web uv pip compile requirements.in --generate-hashes --python-version 3.14 --no-header -o requirements.txt
   docker compose run --rm --no-deps web uv pip compile requirements-dev.in -c requirements.txt --generate-hashes --python-version 3.14 --no-header -o requirements-dev.txt
   docker compose up -d --build --wait
   ```

3. If you change ruff's version, change its `rev:` in `.pre-commit-config.yaml` too.

## Settings and secrets

- Every setting comes from environment variables (`backend/config/settings.py`; template: `.env.example`).
- `DJANGO_ENV=production` refuses unsafe values: debug on, weak secret key, `*` hosts, non-HTTPS
  storage (also the public storage address for phones), upload origins that are not the real
  https:// website, console email, the console/memory OTP sender, a local-memory or dummy cache
  (they break rate limits), and the draft privacy notice (`backend/config/safety.py`). New dev-only
  backends must be added there.
- Behind a proxy (Cloudflare, nginx), set `DJANGO_NUM_PROXIES` to the real number of proxies, or the
  per-IP login limits count the wrong address (ADR-0003 §2.2).
- Never commit `.env`, keys, or research data with personal information. `.gitignore` and a
  pre-commit check block them.
- Phone numbers and addresses are **encrypted in the database** with `PII_ENCRYPTION_KEYS`
  (ADR-0002). **Losing those keys = losing that data.** Dev data is fake, but once real data
  exists, back up the keys separately from database backups, and never change `PII_HASH_KEY`.

## Troubleshooting

| Problem | Fix |
|---|---|
| `error during connect` / `dockerDesktopLinuxEngine` | Docker Desktop is not running. Start it and wait for "Engine running". |
| `Set POSTGRES_DB in .env` | You have no `.env` yet. Run `python scripts/make_env.py`. |
| `port is already allocated` | Another project uses that port. Change `WEB_HOST_PORT`, `DB_HOST_PORT` or `STORAGE_*_HOST_PORT` in `.env`. |
| `password authentication failed` after re-creating `.env` | The old database volume still has the old password. `docker compose down -v` (wipes local data), then start again. |
| Apple Silicon Mac: `db` is slow | The PostGIS image is amd64-only and runs under emulation. It works, only slower. |
