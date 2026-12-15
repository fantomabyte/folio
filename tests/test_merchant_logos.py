import base64
import importlib.util
import json
import struct
import zlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('logo_cache', ROOT / 'tools/cache_merchant_logos.py')
logos = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logos)
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aP3kAAAAASUVORK5CYII=')


class MerchantLogoTests(unittest.TestCase):
    def test_catalog_covers_requested_merchants_and_unique_ids(self):
        catalog = json.loads(logos.CATALOG.read_text())
        ids = [e['id'] for e in catalog]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue({'costco','spotify','round-rock','venmo','petsmart','tracfone','academy','atmos-energy','shutterfly','dutch-bros','usaa','kohls','natural-grocers'} <= set(ids))
        self.assertGreaterEqual(len(ids), 100)

    def test_https_and_host_restriction(self):
        allowed = ('example.com',)
        self.assertTrue(logos.valid_url('https://www.example.com/icon.png', allowed))
        for url in ('http://example.com/icon.png','https://example.com.evil.test/icon.png',
                    'https://example.com@evil.test/icon.png','https://example.com:8080/icon.png',
                    'https://127.0.0.1/icon.png'):
            self.assertFalse(logos.valid_url(url, allowed))

    def test_raster_validation(self):
        self.assertEqual(logos.image_type(PNG), 'png')
        self.assertIsNone(logos.image_type(b'<svg xmlns="http://www.w3.org/2000/svg"/>'))
        self.assertIsNone(logos.image_type(b'<html>Not an image</html>'))
        self.assertIsNone(logos.image_type(PNG[:-8]))
        self.assertIsNone(logos.image_type(b'x' * (logos.MAX_ICON + 1)))

    def test_html_declared_icon(self):
        parser = logos.Icons()
        parser.feed('<link rel="shortcut icon" href="/icon.ico"><link rel="stylesheet" href="/style.css"><link rel="apple-touch-icon" href="/touch.png">')
        self.assertEqual(parser.urls, ['/icon.ico','/touch.png'])

    def test_local_cache_reused_and_no_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            entry = {'id':'costco','domain':'www.costco.com'}
            with patch.object(logos, 'official_icon', return_value=PNG) as fetch:
                self.assertEqual(logos.cache_one(entry,cache), ('costco','png','website'))
                self.assertEqual(logos.cache_one(entry,cache), ('costco','png','cached'))
                fetch.assert_called_once_with('www.costco.com')
            self.assertEqual((cache/'costco.png').read_bytes(), PNG)

    def test_opt_in_fallback_and_generic_rejection(self):
        entry = {'id':'spotify','domain':'www.spotify.com'}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(logos,'official_icon',return_value=None), patch.object(logos,'public_favicon',return_value=PNG) as public:
                cache = Path(tmp)
                self.assertEqual(logos.cache_one(entry,cache), ('spotify',None,'unavailable'))
                public.assert_not_called()
                self.assertEqual(logos.cache_one(entry,cache,True,generic=PNG), ('spotify',None,'unavailable'))
                self.assertEqual(logos.cache_one(entry,cache,True), ('spotify','png','public favicon service'))

    def test_refresh_prefers_larger_and_does_not_downgrade(self):
        def png(size):
            def chunk(kind,data):
                return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
            return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',size,size,8,0,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+b'\x80'*size)*size))+chunk(b'IEND',b'')
        low,high=png(16),png(128)
        self.assertEqual(logos.icon_size(high),128)
        entry={'id':'costco','domain':'www.costco.com'}
        with tempfile.TemporaryDirectory() as tmp:
            cache=Path(tmp)
            with patch.object(logos,'official_icon',return_value=low),patch.object(logos,'public_favicon',return_value=high):
                self.assertEqual(logos.cache_one(entry,cache,True,True),('costco','png','public favicon service'))
            with patch.object(logos,'official_icon',return_value=low),patch.object(logos,'public_favicon',return_value=low):
                self.assertEqual(logos.cache_one(entry,cache,True,True),('costco','png','cached (higher resolution)'))
            self.assertEqual((cache/'costco.png').read_bytes(),high)

    def test_official_icon_falls_back_from_html(self):
        def fake_fetch(url, allowed, limit=logos.MAX_ICON):
            if url.endswith('/'):
                return b'<link rel="icon" href="https://evil.test/icon.png"><link rel="icon" href="/safe.png">',url
            if url.endswith('/favicon.ico'):raise OSError('No conventional icon')
            self.assertEqual(url,'https://example.com/safe.png')
            return PNG,url
        with patch.object(logos,'fetch',side_effect=fake_fetch):
            self.assertEqual(logos.official_icon('example.com'),PNG)


if __name__ == '__main__':
    unittest.main()
