"""Contrast regression checks for the theme tokens (WCAG 2.1 SC 1.4.3/1.4.11)."""
import itertools
import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / 'static'


def luminance(hex_color):
    channels = [int(hex_color[i:i+2], 16) / 255 for i in (1, 3, 5)]
    linear = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in channels]
    return sum(x * w for x, w in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast(a, b):
    lo, hi = sorted((luminance(a), luminance(b)))
    return (hi + 0.05) / (lo + 0.05)


class Themes(unittest.TestCase):
    def setUp(self):
        css = (STATIC / 'themes.css').read_text()
        self.palettes = {name: dict(re.findall(r'--([a-z-]+):\s*(#[0-9a-f]{6})', body))
                         for name, body in re.findall(r'data-theme="([a-z]+)"\]\s*\{([^}]+)\}', css)}
        self.surfaces = ('bg', 'sidebar', 'panel', 'input', 'secondary', 'selected', 'track')

    def test_all_palettes_text(self):
        self.assertEqual(set(self.palettes), {'dark', 'light', 'ocean', 'forest', 'sunset', 'contrast'})
        for name, p in self.palettes.items():
            for fg, bg in itertools.product(('text', 'muted', 'accent', 'danger'), self.surfaces):
                with self.subTest(theme=name, foreground=fg, background=bg):
                    self.assertGreaterEqual(contrast(p[fg], p[bg]), 4.5)
            self.assertGreaterEqual(contrast(p['on-accent'], p['accent']), 4.5, name)

    def test_controls_focus_and_chart_marks(self):
        for name, p in self.palettes.items():
            for fg, bg in itertools.product(('border', 'focus', 'accent', 'danger'), self.surfaces):
                with self.subTest(theme=name, foreground=fg, background=bg):
                    self.assertGreaterEqual(contrast(p[fg], p[bg]), 3)

    def test_styles_use_theme_tokens(self):
        css = (STATIC / 'style.css').read_text()
        self.assertEqual(re.findall(r'#[0-9a-fA-F]{3,8}\b', css), ['#000a'])  # translucent modal backdrop
        html = (STATIC / 'index.html').read_text()
        self.assertLess(html.index('/static/themes.js'), html.index('/static/app.js'))
        self.assertLess(html.index('/static/themes.css'), html.index('/static/style.css'))
        self.assertIn('FolioThemes.attach()', (STATIC / 'app.js').read_text())
