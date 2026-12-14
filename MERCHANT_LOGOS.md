# Merchant logos

Folio matches public brand names and common statement aliases against `static/merchant/catalog.json`. Its initial catalog contains 101 brands, including Costco, Spotify, City of Round Rock, Venmo, PetSmart, TracFone and Academy Sports.

## Populate the local cache

```bash
python tools/cache_merchant_logos.py --favicon-fallback
```

This one-time command contacts the catalog's public websites for raster icons. The optional `--favicon-fallback` flag uses Google's public favicon endpoint when direct retrieval fails. The endpoint is best-effort, not a guaranteed service. Without the flag, only the catalog websites are contacted. Neither mode reads the transaction register, Plaid, account identifiers, dates, amounts or other financial data. Remote sites can see your network IP and their own public icon requests. The catalog itself is static, not generated from the user's transaction history.

Cached images and the cache index are ignored by Git. Do not commit third-party icon files to the public repository. Logos are owned by their respective organizations and are used for merchant identification, not endorsement. Check applicable usage rights. Some websites return only SVG icons, block downloads, or redirect to another host. The downloader accepts bounded PNG/ICO files, checks HTTPS redirects against the approved hosts, and falls back to initials if a logo cannot be obtained. The existing three bundled marks remain available as a fallback. Favicons may differ from full official wordmarks. No external requests are made by the transaction table, and a broken image is replaced by the merchant initial.

For a small retry, run `python tools/cache_merchant_logos.py --favicon-fallback --only costco spotify round-rock venmo petsmart tracfone academy`. For an existing icon update, add `--refresh`. The script skips validated local files by default. After adding new public domain and alias entries to `static/merchant/catalog.json`, rerun the script. Refresh the browser after caching. The patch does not touch the financial database or contact Plaid.

## Pi deployment

The cache is optional and is not in Git or the standard encrypted financial backup. After deploying Folio to pi-node1, run the same cache command from the installed Folio repository on the Pi (or copy the cache directory privately). This requires no subscription or API key. Do not enable any live remote logo lookups in the application. A restored installation can regenerate the cache.

## Tests

`python -m unittest discover -s tests -q` covers the Python catalog and downloader using synthetic images and mocked network responses. If Node is installed, `node --test tests/merchant_logos.test.js` also exercises matching and local image markup. Node is not a runtime dependency of Folio.
