#!/usr/bin/env python3
"""Cache public website icons locally. Does not read Folio data or credentials."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import struct
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit, urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / 'static/merchant/catalog.json'
CACHE = ROOT / 'static/merchant/cache'
MAX_ICON = 512 * 1024
MAX_HTML = 512 * 1024
TIMEOUT = 5


def valid_url(url, allowed):
    p = urlsplit(url)
    try:
        return (p.scheme == 'https' and p.hostname is not None and
                p.username is None and p.password is None and p.port in (None, 443) and
                any(p.hostname == h or p.hostname.endswith('.' + h) for h in allowed))
    except ValueError:
        return False


class RestrictedRedirect(HTTPRedirectHandler):
    def __init__(self, allowed):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not valid_url(newurl, self.allowed):
            raise URLError('Redirect outside approved HTTPS hosts')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, allowed, limit=MAX_ICON):
    if not valid_url(url, allowed):
        raise URLError('URL outside approved HTTPS hosts')
    opener = build_opener(RestrictedRedirect(allowed))
    req = Request(url, headers={'User-Agent': 'Folio-Local-Icon-Cache/1.0',
                                'Accept': '*/*'})
    with opener.open(req, timeout=TIMEOUT) as response:
        if not valid_url(response.geturl(), allowed):
            raise URLError('Unexpected final URL')
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Response exceeds size limit')
        return data, response.geturl()


def image_type(data):
    # Only passive raster formats. Reject HTML, SVG, scripts and oversized files.
    if not 0 < len(data) <= MAX_ICON:
        return None
    if len(data) >= 45 and data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR':
        w, h = struct.unpack('>II', data[16:24])
        if 0 < w <= 1024 and 0 < h <= 1024 and data.endswith(b'IEND\xaeB`\x82'):
            return 'png'
    if len(data) >= 22 and data[:4] == b'\0\0\x01\0':
        count = int.from_bytes(data[4:6], 'little')
        if 0 < count <= 64 and 6 + 16 * count <= len(data):
            for i in range(count):
                size, offset = struct.unpack_from('<II', data, 6 + 16*i + 8)
                if size == 0 or offset < 6 + 16*count or offset + size > len(data):
                    return None
            return 'ico'
    # Additional formats are intentionally not downloaded without a decoder.
    return None


def icon_size(data):
    kind=image_type(data or b'')
    if kind=='png':return min(struct.unpack('>II',data[16:24]))
    if kind=='ico':
        count=int.from_bytes(data[4:6],'little')
        return max(min(data[6+16*i] or 256,data[7+16*i] or 256) for i in range(count))
    return 0


class Icons(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag != 'link':
            return
        a = dict(attrs)
        rel = (a.get('rel') or '').lower().split()
        href = a.get('href')
        if href and ('icon' in rel or 'apple-touch-icon' in rel or
                     'apple-touch-icon-precomposed' in rel):
            self.urls.append(href)


def official_icon(domain):
    base = domain.removeprefix('www.')
    allowed = (base,)
    root = 'https://' + domain + '/'
    # Prefer declared icons, then the conventional favicon path.
    candidates = []
    try:
        body, final = fetch(root, allowed, MAX_HTML)
        parser = Icons()
        parser.feed(body.decode('utf-8', 'replace'))
        candidates = [urljoin(final, href) for href in parser.urls[:16]]
        # Larger touch icons usually render more cleanly than 16px favicons.
        candidates.sort(key=lambda u: 'apple-touch' not in u.lower())
    except (OSError, ValueError):
        pass
    candidates.append(urljoin(root, 'favicon.ico'))
    best=None
    for url in list(dict.fromkeys(candidates))[:6] + ([urljoin(root, 'favicon.ico')] if len(candidates)>6 else []):
        try:
            if not valid_url(url, allowed):
                continue
            data, _ = fetch(url, allowed)
            if image_type(data) and icon_size(data)>icon_size(best):
                best=data
                if icon_size(best)>=256:return best
        except (OSError, ValueError):
            continue
    return best


def public_favicon(domain):
    url = 'https://www.google.com/s2/favicons?' + urlencode({'domain':domain, 'sz':256})
    try:
        data, _ = fetch(url, ('google.com','gstatic.com'))
        return data if image_type(data) else None
    except (OSError, ValueError):
        return None


def atomic_write(path, data):
    tmp = path.with_name('.' + path.name + '.tmp')
    with tmp.open('wb') as f:
        f.write(data)
    os.replace(tmp, path)


def existing_icon(cache, slug):
    for ext in ('png','ico'):
        path = cache / f'{slug}.{ext}'
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_ICON:
            if image_type(path.read_bytes()) == ext:
                return ext
    return None


def cache_one(entry, cache, fallback=False, refresh=False, generic=None):
    slug, domain = entry['id'], entry['domain']
    if not re.fullmatch('[a-z0-9-]+', slug) or not re.fullmatch('[a-z0-9.-]+', domain):
        raise ValueError('Invalid catalog record')
    old = existing_icon(cache, slug)
    if old and not refresh:
        return slug, old, 'cached'
    data = official_icon(domain)
    source = 'website'
    if fallback and icon_size(data)<128:
        candidate=public_favicon(domain)
        if candidate and candidate!=generic and icon_size(candidate)>icon_size(data):
            data=candidate
            source='public favicon service'
    if old and icon_size((cache/f'{slug}.{old}').read_bytes())>icon_size(data):
        return slug,old,'cached (higher resolution)'
    if data:
        ext = image_type(data)
        if ext:
            atomic_write(cache / f'{slug}.{ext}', data)
            for other in ('png', 'ico'):
                if other != ext:
                    (cache / f'{slug}.{other}').unlink(missing_ok=True)
            return slug, ext, source
    return slug, old, 'cached' if old else 'unavailable'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--favicon-fallback', action='store_true', help='Use Google public favicon service for fixed catalog domains when direct website retrieval fails')
    p.add_argument('--refresh', action='store_true', help='Re-download existing cached images')
    p.add_argument('--only', nargs='+', metavar='ID', help='Download only specific public catalog IDs')
    args = p.parse_args()
    catalog = json.loads(CATALOG.read_text())
    CACHE.mkdir(parents=True, exist_ok=True)
    if CACHE.is_symlink():
        p.error('Cache directory must not be a symlink')
    requested = set(args.only or [])
    if requested - {e['id'] for e in catalog}:
        p.error('Unknown merchant ID')
    selected = [e for e in catalog if not requested or e['id'] in requested]
    generic = public_favicon('example.invalid') if args.favicon_fallback else None
    print(f'Caching public icons for {len(selected)} catalog merchants. No financial data is read.', flush=True)
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(cache_one, e, CACHE, args.favicon_fallback, args.refresh, generic) for e in selected]
        for f in as_completed(futures):
            slug, ext, source = f.result()
            print(f'{slug:26} {source}', flush=True)
    index = {e['id']: ext for e in catalog if (ext := existing_icon(CACHE,e['id']))}
    atomic_write(CACHE / 'index.json', (json.dumps(index,sort_keys=True,indent=2)+'\n').encode())
    missing = [e['id'] for e in catalog if e['id'] not in index]
    print(f'Cached {len(index)} of {len(catalog)} public icons. Missing icons use built-in marks or initials.')
    if missing:
        print('Unavailable:', ', '.join(missing))


if __name__ == '__main__':
    main()
