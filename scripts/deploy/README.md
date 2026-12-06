# Put To-Let on a server

Everything runs on **one Linux server with Docker**: Caddy (automatic HTTPS), the web app,
the background worker, PostgreSQL + PostGIS and the photo/video storage. One domain for all of
it. Tested with Ubuntu 24.04 LTS on a 2 vCPU / 4 GB RAM / 40 GB disk machine (amd64).

Two modes:

| Mode | For | Works at once? |
|---|---|---|
| `demo` | Showing To-Let to people: 14 drawn sample homes (2 waiting for the reviewer), one-tap sign-in for the team's screens (with a key), the phone code on screen, no real SMS or WhatsApp | Yes |
| `production` | The real pilot: real homes, staff passwords, real SMS codes and WhatsApp messages | After you add the accounts and keys below |

## 1. A server and a name

1. Rent a Linux server (any provider: DigitalOcean, Hetzner, AWS Lightsail, an Indian host).
   Open ports **80** and **443** in its firewall.
2. A name for it:
   - a **demo** can use the server's IP with sslip.io, no domain to buy: if the IP is
     `203.0.113.7`, the name is `203.0.113.7.sslip.io`;
   - **production** needs your domain: add a DNS `A` record (e.g. `homes.example.in`) pointing to
     the server's IP, and wait until `ping homes.example.in` answers with that IP.

## 2. Install and start

On the server (as a user who may run Docker):

```sh
curl -fsSL https://get.docker.com | sh            # Docker + Compose
git clone https://github.com/Dwelics/to-let.git
cd to-let
python3 scripts/deploy/setup.py                   # asks the name and the mode; writes scripts/deploy/.env
docker compose -f scripts/deploy/compose.yml up -d --build --wait
```

The first start takes a few minutes (it builds the image, prepares the database and, in demo
mode, draws the sample homes). Then open `https://<your name>/`.

- **Demo:** the team's screens are on `https://<your name>/demo/?key=<DEMO_KEY>` (the key is in
  `scripts/deploy/.env`). Share that link only with people who may try them.
- **Production:** first fill in the REQUIRED lines (section 4), start again, then make the first
  back-office account:
  `docker compose -f scripts/deploy/compose.yml exec web python manage.py createsuperuser`
  The back office is at `https://<your name>/<DJANGO_ADMIN_URL>` (also in the .env file).

## 3. Every day

| What | How |
|---|---|
| See if it runs | `docker compose -f scripts/deploy/compose.yml ps` (all `healthy`) |
| Read the logs | `docker compose -f scripts/deploy/compose.yml logs -f web worker` |
| Update to the newest code | `git pull` then `docker compose -f scripts/deploy/compose.yml up -d --build --wait` |
| Back up | `sh scripts/deploy/backup.sh` (database + photos into `scripts/deploy/backups/`) |
| Put a backup back | `sh scripts/deploy/restore.sh scripts/deploy/backups/<folder>` |
| Stop | `docker compose -f scripts/deploy/compose.yml down` (the data stays) |

Back up every night (e.g. `crontab -e`: `0 3 * * * sh /home/you/to-let/scripts/deploy/backup.sh`)
and copy `scripts/deploy/backups/` off the server. **Keep a copy of `scripts/deploy/.env`
somewhere safe and separate:** its PII keys are needed to read the phone numbers in any backup.

## 4. What only the owner can do (production)

Each is a line to fill in `scripts/deploy/.env`; the server refuses to start until the
REQUIRED ones are there (it says exactly which).

1. **Phone codes by SMS (MSG91)** — an MSG91 account; register your business and an OTP SMS
   template on the DLT portal (India's SMS rule; a few days); put `MSG91_AUTH_KEY` and
   `MSG91_OTP_TEMPLATE_ID` (and `MSG91_OTP_TEMPLATE_ID_KN` for Kannada). The template's text:
   `Your To-Let code is ##OTP##. It works for 5 minutes. Don't share it.` (+ the WebOTP line).
2. **WhatsApp messages (Meta's Cloud API)** — a Meta Business account, business verification, a
   phone number for WhatsApp, and an approved message template for every key in
   `backend/apps/outbox/messages.py` (the owner's weekly "still free?" and its replies, the
   seeker's alert, and Post a home's question to the owner, its reminder, the two replies to the
   owner's yes and "your home is on To-Let now", and `poster_live`: an owner's own home is live,
   with its link and Premium; their words are in the copy deck §5, §18 and §20).
   Put `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_APP_SECRET` and
   `WHATSAPP_TEMPLATES` (JSON, e.g.
   `{"owner_check": {"name": "owner_weekly_check", "language": {"en": "en", "kn": "kn"}}}`).
3. **Email** for staff (password resets): any SMTP service; `DJANGO_EMAIL_HOST`, user, password.
4. **The privacy notice** — have a lawyer check the text on `/privacy/`, then set
   `PRIVACY_NOTICE_VERSION` (e.g. `2027-01-v1`).
5. **A grievance officer** (IT Rules 2021) — a name and contact for the help pages.
6. **The help number** seekers and the team call: `SEEKER_HELP_PHONE`, `TEAM_HELP_PHONE`.
   `WHATSAPP_PUBLIC_NUMBER` is where owners ask for Premium; `PREMIUM_PRICE_RUPEES` (empty: the
   page says "ask us the price") and `PREMIUM_DAYS` (7). Staff turn Premium on in the back
   office (Listings → the action "Premium") after the owner pays.
7. After a week of working HTTPS, raise `DJANGO_SECURE_HSTS_SECONDS` to `31536000`.

## 5. Other ways

- **A cloud bucket instead of the storage container** (Cloudflare R2 / AWS S3): set
  `S3_ENDPOINT_URL` (https), `S3_PUBLIC_ENDPOINT_URL`, the keys and the bucket, and remove the
  `storage` service and the bucket route in `Caddyfile`.
- **A managed database** (with PostGIS): set `POSTGRES_HOST`/`PORT`/`DB`/`USER`/`PASSWORD` and
  remove the `db` service.
- **Try the kit on a laptop:** `--domain localhost` with `HTTP_PORT=8080 HTTPS_PORT=8443` (Caddy
  makes its own local certificate; your browser will warn once).
