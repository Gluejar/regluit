"""Regression tests for #1331 (part 2): the add-an-edition page used to 500
(EditionForm touched .relators on an unsaved Edition), and the cover upload on
the edit page used a leading-slash storage name."""
import io
import os
import tempfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.test.utils import override_settings
from PIL import Image

from regluit.core.models import Edition, Work


class NewEditionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('editor', 'e@example.org', 'pw', is_staff=True)
        self.work = Work.objects.create(title='A Book', language='en')
        self.edition = Edition.objects.create(work=self.work, title='A Book')
        self.client.login(username='editor', password='pw')

    def test_new_edition_page_loads(self):
        resp = self.client.get('/new_edition/%s/' % self.work.id)
        self.assertEqual(resp.status_code, 200)

    def test_cover_upload_is_stored(self):
        buf = io.BytesIO()
        Image.new('RGB', (4, 4), 'red').save(buf, 'PNG')
        png = buf.getvalue()
        data = {
            'title': 'A Book', 'language': 'en', 'age_level': '',
            'id_type': 'isbn', 'id_value': '', 'add_author_relation': 'aut',
            'coverfile': SimpleUploadedFile('cover.png', png, content_type='image/png'),
        }
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            # The view writes via storage.open(), which (unlike save()) does not
            # create parent directories on FileSystemStorage; S3 has no such need.
            os.makedirs(os.path.join(media_root, 'Users', 'editor', 'covers', str(self.edition.pk)))
            resp = self.client.post('/new_edition/%s/%s' % (self.work.id, self.edition.id), data)
            self.assertEqual(resp.status_code, 302, resp.content[:500])
            self.assertTrue(os.path.exists(os.path.join(
                media_root, 'Users', 'editor', 'covers', str(self.edition.pk), 'cover.png')))
