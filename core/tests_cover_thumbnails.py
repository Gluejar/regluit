"""Offline checks that cover thumbnailing (sorl-thumbnail's PIL engine, via
regluit.core.covers.make_cover_thumbnail) still works across Pillow upgrades.
Source images are generated in memory and written to a temp MEDIA_ROOT, so no
network is used."""
import io
import os
import shutil
import tempfile

from django.test import TestCase
from django.test.utils import override_settings
from PIL import Image

from sorl.thumbnail import get_thumbnail as sorl_get_thumbnail

from regluit.core.covers import make_cover_thumbnail

SRC_W, SRC_H = 120, 200


def _jpeg_with_orientation(orientation=6):
    # Stored 120x200; orientation 6 means "rotate 90 on display" -> 200x120.
    im = Image.new('RGB', (SRC_W, SRC_H), (200, 30, 30))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buf = io.BytesIO()
    im.save(buf, 'JPEG', exif=exif)
    return buf.getvalue()


def _png_rgba():
    buf = io.BytesIO()
    Image.new('RGBA', (SRC_W, SRC_H), (0, 128, 0, 100)).save(buf, 'PNG')
    return buf.getvalue()


def _gif_palette():
    buf = io.BytesIO()
    Image.new('P', (SRC_W, SRC_H), 3).save(buf, 'GIF')
    return buf.getvalue()


class CoverThumbnailTests(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp(prefix='cover-thumb-test-')
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)

    def _put(self, name, data):
        path = os.path.join(self.media_root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        return name

    def _thumb(self, name, geometry='x80', **options):
        self.assertTrue(make_cover_thumbnail(name, geometry, **options))
        thumb = sorl_get_thumbnail(name, geometry, **options)
        self.assertTrue(thumb.exists())
        with thumb.storage.open(thumb.name) as f:
            return Image.open(io.BytesIO(f.read())).copy()

    def test_png_rgba(self):
        name = self._put('covers/a.png', _png_rgba())
        im = self._thumb(name)
        self.assertEqual(im.height, 80)
        self.assertIn(im.mode, ('RGB', 'RGBA'))

    def test_gif_palette(self):
        name = self._put('covers/a.gif', _gif_palette())
        im = self._thumb(name)
        self.assertEqual(im.height, 80)
        self.assertIn(im.mode, ('RGB', 'RGBA', 'P'))

    def test_jpeg_exif_orientation(self):
        # Must not crash on the EXIF path; rotated 120x200 -> 200x120, so x80 gives 80 high.
        name = self._put('covers/a.jpg', _jpeg_with_orientation(6))
        im = self._thumb(name)
        self.assertEqual(im.height, 80)
        self.assertGreater(im.width, im.height)  # rotation was applied
        self.assertEqual(im.mode, 'RGB')

    def test_width_geometry(self):
        buf = io.BytesIO()
        Image.new('RGB', (SRC_W, SRC_H), (30, 30, 200)).save(buf, 'JPEG')
        name = self._put('covers/b.jpg', buf.getvalue())
        im = self._thumb(name, '60')
        self.assertEqual(im.width, 60)

    def test_not_an_image_returns_false(self):
        name = self._put('covers/bad.jpg', b'this is not an image')
        self.assertFalse(make_cover_thumbnail(name, 'x80'))
