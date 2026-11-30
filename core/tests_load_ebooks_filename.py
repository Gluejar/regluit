"""Regression test for #1331: load_ebooks() must not hand Django's storage a
name with a leading slash. Django's Storage.save rejects absolute names with
SuspiciousFileOperation ("Detected path traversal attempt")."""
import os
import tempfile
from unittest import mock

from django.core.files.base import ContentFile
from django.test import TestCase
from django.test.utils import override_settings

from regluit.core.bookloader import BasePandataLoader
from regluit.core.models import Ebook, EbookFile, Edition, Work
from regluit.core.pandata import Pandata


class LoadEbooksFilenameTests(TestCase):
    def test_load_ebooks_saves_file_without_leading_slash(self):
        work = Work.objects.create(title="Web page book", language='en')
        edition = Edition.objects.create(work=work, title="Web page book")
        metadata = Pandata()
        metadata.metadata = {
            'download_url_pdf': 'https://example.org/book.pdf',
            'rights_url': 'https://creativecommons.org/licenses/by/4.0/',
        }
        fake = (ContentFile(b'%PDF-1.4 minimal'), 'pdf')
        with tempfile.TemporaryDirectory() as media_root, \
                override_settings(MEDIA_ROOT=media_root), \
                mock.patch('regluit.core.bookloader.loader.load_ebookfile', return_value=fake):
            BasePandataLoader('https://example.org/').load_ebooks(metadata, edition)

            ebf = EbookFile.objects.get(edition=edition)
            # The file the EbookFile points at exists, and it is the only file
            # written (no orphaned copy under loaded/).
            self.assertTrue(ebf.file.storage.exists(ebf.file.name))
            written = [os.path.join(d, f) for d, _, fs in os.walk(media_root) for f in fs]
            self.assertEqual(len(written), 1, written)

        self.assertEqual(ebf.format, 'pdf')
        self.assertTrue(ebf.file.name.endswith('.pdf'))
        ebook = Ebook.objects.get(edition=edition)
        self.assertEqual(ebf.ebook, ebook)
        self.assertEqual(ebook.format, 'pdf')
