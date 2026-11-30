"""Regression test for #1331 (part 2): store_doab_cover() must not hand Django's
storage a name with a leading slash. Storage.save() rejects absolute names with
SuspiciousFileOperation; store_doab_cover swallows that in a broad except and
returns (None, False), so the cover silently never gets stored."""
import io
import os
import tempfile
from unittest import mock

from django.test import TestCase
from django.test.utils import override_settings
from PIL import Image

from regluit.core.loaders import doab


def _png_bytes():
    buf = io.BytesIO()
    Image.new('RGB', (4, 4), 'red').save(buf, 'PNG')
    return buf.getvalue()


class StoreDoabCoverTests(TestCase):
    def test_store_doab_cover_stores_file(self):
        resp = mock.Mock(status_code=200, content=_png_bytes(),
                         headers={'content-type': 'image/png'})
        with tempfile.TemporaryDirectory() as media_root, \
                override_settings(MEDIA_ROOT=media_root), \
                mock.patch.object(doab, 'doab_cover', return_value='https://example.org/c.png'), \
                mock.patch.object(doab, 'bitstream_breaker_open', return_value=False), \
                mock.patch.object(doab.requests, 'get', return_value=resp):
            url, new = doab.store_doab_cover('abc123', redo=True)
            self.assertTrue(new)
            self.assertIsNotNone(url)
            self.assertTrue(os.path.exists(os.path.join(media_root, 'doab', 'abc123')))
