"""Explicit private HTTPS reverse proxy allowlist; never trust remote identity headers."""
import re
from urllib.parse import urlsplit

LOCAL = ('127.0.0.1', 'localhost', 'testserver', '::1')


def configured_origin(value):
    if not value:
        return ''
    try:
        u = urlsplit(value)
        if (u.scheme != 'https' or not u.hostname or not re.fullmatch(
                r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+\.ts\.net', u.hostname)
                or u.username or u.password or u.path or u.query or u.fragment
                or u.port not in (None, 8443, 8444) or value != 'https://' + u.netloc):
            raise ValueError()
    except ValueError:
        raise ValueError('FOLIO_HTTPS_ORIGIN must be an exact Tailscale HTTPS origin on port 8443, 8444 or 443') from None
    return value


def request_origin(request, live, value):
    """Only loopback-bound Uvicorn with proxy_headers=False may use this path."""
    h = request.headers
    if h.get('tailscale-funnel-request'):
        return None
    if h.get('x-forwarded-host') or h.get('x-forwarded-proto'):
        try:
            origin = configured_origin(value) if live else ''
        except ValueError:
            return None
        if (not origin or not request.client or request.client.host not in ('127.0.0.1', '::1')
                or h.get('x-forwarded-proto') != 'https'
                or h.get('x-forwarded-host') != urlsplit(origin).netloc
                or (request.url.hostname not in LOCAL and h.get('host') != urlsplit(origin).netloc)):
            return None
        return origin
    if request.url.hostname not in LOCAL:
        return None
    return str(request.base_url).rstrip('/')
