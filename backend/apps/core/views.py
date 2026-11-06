"""Health endpoints for Docker, uptime monitors and (later) the load balancer.

/healthz = liveness: the Django process is up. No database or storage calls, so a
           slow dependency never makes Docker restart a healthy web container.
/readyz  = readiness: the database (with PostGIS) and object storage both answer.
Responses never include versions, hosts or error details; those go to the logs.
"""

import logging

from django.db import connection
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.core import storage

logger = logging.getLogger(__name__)


@never_cache
@require_GET
def healthz(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"status": "ok"})


@never_cache
@require_GET
def readyz(request: HttpRequest) -> JsonResponse:
    checks = {"database": _check_database(), "storage": _check_storage()}
    ready = all(result == "ok" for result in checks.values())
    return JsonResponse(
        {"status": "ok" if ready else "error", "checks": checks},
        status=200 if ready else 503,
    )


def _check_database() -> str:
    try:
        with connection.cursor() as cursor:
            # Fails if PostgreSQL is down OR the PostGIS extension is missing.
            cursor.execute("SELECT PostGIS_Lib_Version()")
            cursor.fetchone()
    except Exception:
        logger.exception("Readiness check failed: database")
        return "error"
    return "ok"


def _check_storage() -> str:
    try:
        storage.check_bucket()
    except Exception:
        logger.exception("Readiness check failed: object storage")
        return "error"
    return "ok"
