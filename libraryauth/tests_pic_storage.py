"""Regression test for #1331 (part 2): pic_storage_url() must not hand Django's
storage a name with a leading slash (Storage.save rejects it; the broad except
in pic_storage_url would then silently return None)."""
import os
import tempfile
from unittest import mock

from django.test import TestCase
from django.test.utils import override_settings

from regluit.libraryauth import auth


class PicStorageUrlTests(TestCase):
    def test_pic_storage_url_stores_file(self):
        resp = mock.Mock(content=b'\x89PNG fake', headers={'content-type': 'image/png'})
        with tempfile.TemporaryDirectory() as media_root, \
                override_settings(MEDIA_ROOT=media_root), \
                mock.patch.object(auth.requests, 'get', return_value=resp):
            url = auth.pic_storage_url('someuser', 'twitter', 'https://example.org/p.png')
            self.assertIsNotNone(url)
            self.assertTrue(os.path.exists(os.path.join(media_root, 'pic', 'twitter', 'someuser')))
