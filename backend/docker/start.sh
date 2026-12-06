#!/bin/sh
# Start one To-Let container (ADR-0010 D-56, D-58). Run from /app:
#   sh docker/start.sh web      prepare, then serve with gunicorn (the production image)
#   sh docker/start.sh dev      prepare, then runserver with autoreload (docker-compose.yml)
#   sh docker/start.sh worker   the background jobs (Procrastinate)
# "prepare" runs at every start and is safe to repeat: the database migrations, the media
# bucket, HSR's area shapes and Bengaluru's areas (only when there are none), the database cache's table (only when
# the cache is the database) and, in demo mode, the demo homes (only when there are none).
set -eu

# TOLET_DEMO is on like Django reads it (config/env.py): 1, true, yes or on, in any case.
demo_mode_on() {
    case "$(printf '%s' "${TOLET_DEMO:-}" | tr '[:upper:]' '[:lower:]')" in
        1 | true | yes | on) return 0 ;;
        *) return 1 ;;
    esac
}

prepare() {
    python manage.py migrate --noinput
    python manage.py init_storage
    python manage.py load_localities --if-empty
    # Bengaluru's areas and PIN codes (D-68): only the first time.
    python manage.py load_areas --if-empty
    # Makes the table only for a database cache (a server's default); otherwise does nothing.
    python manage.py createcachetable
    if demo_mode_on; then
        # The demo homes (D-57). If making them fails, the site still starts, without them:
        # the error is above in this log, and the next start tries again.
        python manage.py seed_demo --if-empty ||
            echo "start.sh: no demo homes this time (seed_demo failed, see above); starting anyway."
    fi
}

case "${1:-web}" in
    web)
        prepare
        # The static files, compressed for WhiteNoise (the production image serves them itself).
        python manage.py collectstatic --noinput --verbosity 0
        # gthread workers: WEB_CONCURRENCY processes x WEB_THREADS threads. Only Caddy reaches
        # this port (scripts/deploy/compose.yml), so its X-Forwarded-* headers are trusted.
        exec gunicorn config.wsgi:application \
            --bind 0.0.0.0:8000 \
            --workers "${WEB_CONCURRENCY:-2}" \
            --threads "${WEB_THREADS:-4}" \
            --timeout "${WEB_TIMEOUT:-60}" \
            --graceful-timeout 30 \
            --keep-alive 5 \
            --max-requests 1000 \
            --max-requests-jitter 100 \
            --forwarded-allow-ips "*" \
            --worker-tmp-dir /dev/shm
        ;;
    dev)
        prepare
        exec python manage.py runserver 0.0.0.0:8000
        ;;
    worker)
        exec python manage.py procrastinate worker
        ;;
    *)
        echo "usage: sh docker/start.sh web|dev|worker" >&2
        exit 2
        ;;
esac
