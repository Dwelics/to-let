"""The production image's health check: is this container's web server answering /healthz?

Docker runs it every 30 seconds (backend/Dockerfile). It asks with the site's own name (the
first of DJANGO_ALLOWED_HOSTS): Django refuses any other Host, and a server knows only its
domain. Exit 0 = healthy, 1 = not. Standard library only.
"""

from __future__ import annotations

import os
import sys
import urllib.request


def main() -> int:
    hosts = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
    # ".example.com" (a domain and its subdomains) -> "example.com".
    host = hosts[0].lstrip(".") if hosts else "localhost"
    request = urllib.request.Request("http://127.0.0.1:8000/healthz", headers={"Host": host})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:  # noqa: S310
            return 0 if response.status == 200 else 1
    except OSError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
