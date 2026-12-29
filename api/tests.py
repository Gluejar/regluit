"""
external library imports
"""
import json
import re
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import patch

"""
django imports
"""
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection, OperationalError
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.test.client import Client
from django.utils.timezone import now

"""
regluit imports
"""
import regluit.core.isbn

from regluit.core import models
from regluit.core.facets import get_facet_object
from regluit.api import models as apimodels

class ApiTests(TestCase):
    fixtures = ['initial_data.json', 'neuromancer.json']
    work_id=None

    def setUp(self):
        edition = models.Edition.objects.get(pk=1)
        self.work_id=edition.work_id
        campaign = models.Campaign.objects.create(
            name=edition.work.title,
            work=edition.work,
            description='Test Campaign',
            deadline=now(),
            target=Decimal('1000.00'),
        )
        self.user = User.objects.create_user('test', 'test@example.org', 'testpass')
        self.client = Client()
        ebook = models.Ebook.objects.create(
            url="http://example.com/ebook",
            provider="github",
            rights='CC BY',
            format='epub',
            edition=edition,
        )

    def test_widget(self):
        r = self.client.get('/api/widget/0441007465/')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/widget/%s/'%self.work_id)
        self.assertEqual(r.status_code, 200)

    def test_widget_unknown_ids_return_empty_widget(self):
        # Regression for #1156: bad identifiers must render an empty widget (200),
        # not raise an uncaught exception (500).
        # non-numeric token (length != 10/13) -> safe_get_work raises Work.DoesNotExist
        r = self.client.get('/api/widget/featured4iL7gEXx/')
        self.assertEqual(r.status_code, 200)
        # numeric but no such work
        r = self.client.get('/api/widget/999999999/')
        self.assertEqual(r.status_code, 200)
        # invalid ISBN-10 -> convert_10_to_13 returns None (was len(None) TypeError)
        r = self.client.get('/api/widget/ABCDEFGHIJ/')
        self.assertEqual(r.status_code, 200)

class FeedTests(TestCase):
    fixtures = ['initial_data.json', 'neuromancer.json']
    def setUp(self):
        edition = models.Edition.objects.get(pk=1)
        ebook = models.Ebook.objects.create(edition=edition, url='http://example.org/', format='epub', rights='CC BY')
        self.test_work_id = edition.work_id

    def test_opds(self):
        r = self.client.get('/api/opds/creative_commons/')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/opds/epub/?order_by=featured')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/opds/by/pdf/?order_by=popular')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/opds/active_campaigns/?order_by=title')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/opds/?work=%s' % self.test_work_id)
        self.assertEqual(r.status_code, 200)

    def test_opds_root_looks_up_one_date(self):
        # The per-category dates made the root feed very slow in a cold process
        # (a restart empties the cache): 3 of them took 13 of 15 s on test.
        cache.clear()
        with CaptureQueriesContext(connection) as queries:
            r = self.client.get('/api/opds/')
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(queries), 10)
        dates = re.findall(r'<updated>(.*?)</updated>', r.content.decode())
        self.assertGreater(len(dates), 4)
        self.assertEqual(len(set(dates)), 1)
        self.assertTrue(dates[0])

    def test_opds_all_keyword_alias_works(self):
        r = self.client.get('/api/opds/all/kw.Fiction/')
        self.assertEqual(r.status_code, 200)

    def test_opds_keyword_compound_returns_404(self):
        r = self.client.get('/api/opds/kw.Fiction/epub/')
        self.assertEqual(r.status_code, 404)

    def test_opds_single_keyword_works(self):
        r = self.client.get('/api/opds/kw.Fiction/')
        self.assertEqual(r.status_code, 200)

    def test_opdsjson_keyword_compound_returns_404(self):
        r = self.client.get('/api/opdsjson/kw.Fiction/epub/')
        self.assertEqual(r.status_code, 404)

    def test_onix_keyword_compound_returns_404(self):
        r = self.client.get('/api/onix/kw.Fiction/epub/')
        self.assertEqual(r.status_code, 404)

    def test_keyword_feeds_with_work_param(self):
        # A compound keyword path 404s even with ?work= (that early return used
        # to skip facet validation); a single keyword still serves the work.
        for feed in ('opds', 'opdsjson', 'onix'):
            for path, status in (('kw.Fiction/epub', 404), ('epub/kw.Fiction', 404),
                                 ('kw.Fiction/kw.Science', 404), ('kw.Fiction', 200),
                                 ('all/kw.Fiction', 200)):
                url = '/api/%s/%s/?work=%s' % (feed, path, self.test_work_id)
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, status)


    def test_nix(self):
        r = self.client.get('/api/onix/by/')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/onix/cc0/')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/onix/epub/?max=10')
        self.assertEqual(r.status_code, 200)
        r = self.client.get('/api/onix/?work=%s' % self.test_work_id)
        self.assertEqual(r.status_code, 200)

    def test_onix_all_keyword_alias_works(self):
        r = self.client.get('/api/onix/all/kw.Fiction/')
        self.assertEqual(r.status_code, 200)

class SearchFeedGuardTests(TestCase):
    """OPDS search feeds (s.TERM): no facet fan-out; a slow query gets a 503 (#1265)."""
    fixtures = ['initial_data.json', 'neuromancer.json']

    def setUp(self):
        edition = models.Edition.objects.get(pk=1)
        models.Ebook.objects.create(edition=edition, url='http://example.org/',
                                    format='epub', rights='CC BY')

    @staticmethod
    def feed_paths(body):
        # the /api/opds/<path>/ part of every feed link in an XML feed
        return set(re.findall(r'href="https://unglue\.it/api/opds/([^"?]*)', body))

    def test_search_feed_links_only_to_itself(self):
        r = self.client.get('/api/opds/s.neuromancer/?page=1')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertEqual(self.feed_paths(body), {'s.neuromancer/'})
        self.assertIn('Sorted by popularity', body)
        self.assertIn('Previous 10', body)

    def test_non_search_feed_keeps_other_facet_links(self):
        r = self.client.get('/api/opds/epub/')
        self.assertEqual(r.status_code, 200)
        body = b''.join(r.streaming_content).decode()
        self.assertTrue(any(p.startswith('epub/') and p != 'epub/'
                            for p in self.feed_paths(body)))

    def test_json_search_feed_links_only_to_itself(self):
        r = self.client.get('/api/opdsjson/s.neuromancer/')
        self.assertEqual(r.status_code, 200)
        # parse only the links block: the feed puts a comma after every publication
        body = r.content.decode()
        links = json.loads(body.split('"links": ', 1)[1].split(',\n"publications"', 1)[0])
        paths = {l['href'].split('/api/opdsjson/')[1].split('?')[0] for l in links}
        self.assertEqual(paths, {'s.neuromancer/'})

    def test_search_timeout_is_503_without_error_log(self):
        def timed_out(*args, **kwargs):
            raise OperationalError(3024, 'maximum statement execution time exceeded')
            yield
        with patch('regluit.api.opds.opds_feed_for_works', timed_out), \
                self.assertNoLogs('django.request', level='ERROR'):
            r = self.client.get('/api/opds/s.open/pdf/')
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r['Retry-After'], '3600')

    def test_other_database_errors_are_not_swallowed(self):
        def lost(*args, **kwargs):
            raise OperationalError(2013, 'Lost connection to MySQL server')
            yield
        with patch('regluit.api.opds.opds_feed_for_works', lost):
            with self.assertRaises(OperationalError):
                self.client.get('/api/opds/s.open/')

    @skipUnless(connection.vendor == 'mysql', 'max_execution_time is MySQL-only')
    def test_time_limit_is_reset_after_the_request(self):
        r = self.client.get('/api/opds/s.neuromancer/')
        self.assertEqual(r.status_code, 200)
        with connection.cursor() as cursor:
            cursor.execute("SELECT @@SESSION.max_execution_time, @@GLOBAL.max_execution_time")
            session_value, global_value = cursor.fetchone()
        self.assertEqual(session_value, global_value)

class SearchFacetQueryTests(TestCase):
    """What an OPDS search (s.TERM) matches, and how many queries it takes (#1265)."""
    fixtures = ['initial_data.json']

    @classmethod
    def setUpTestData(cls):
        cls.by_title = cls.make_work('Zebra Crossing')
        cls.by_author = cls.make_work('Another Book', author='Zebra, Alice')
        cls.by_subject = cls.make_work('Third Book', subject='zebra')
        # subjects match whole, not in part
        cls.partial_subject = cls.make_work('Fourth Book', subject='zebra finches')
        cls.not_free = cls.make_work('Zebra Not Free', free=False)
        # matches three ways, through two editions: must appear once
        cls.many_ways = cls.make_work('Zebra Again', author='Zebra, Bob', subject='Zebra')
        second = models.Edition.objects.create(title='Zebra Again', work=cls.many_ways)
        second.add_author('Zebra, Carol')

    @staticmethod
    def make_work(title, author=None, subject=None, free=True, fmt='epub'):
        work = models.Work.objects.create(title=title, language='en')
        edition = models.Edition.objects.create(title=title, work=work)
        if author:
            edition.add_author(author)
        if subject:
            models.Subject.objects.get_or_create(name__iexact=subject,
                                                 defaults={'name': subject})[0].works.add(work)
        if free:
            models.Ebook.objects.create(edition=edition, url='http://example.org/%s' % work.pk,
                                        format=fmt, rights='CC BY')
        models.Work.objects.filter(pk=work.pk).update(is_free=free)
        return work

    @staticmethod
    def matches(path):
        return list(get_facet_object(path).get_query_set().distinct()
                    .order_by('pk').values_list('pk', flat=True))

    def test_matches_title_author_and_whole_subject_once_each(self):
        expected = [w.pk for w in (self.by_title, self.by_author, self.by_subject, self.many_ways)]
        self.assertEqual(self.matches('s.zebra'), expected)

    def test_combined_with_a_format(self):
        pdf = self.make_work('Zebra in PDF', fmt='pdf')
        self.assertEqual(self.matches('s.zebra/pdf'), [pdf.pk])
        self.assertEqual(self.matches('pdf/s.zebra'), [pdf.pk])

    def test_author_and_format_may_be_on_different_editions(self):
        work = self.make_work('Fifth Book', fmt='pdf')
        other = models.Edition.objects.create(title='Fifth Book', work=work)
        other.add_author('Zebra, Dan')
        self.assertEqual(self.matches('s.zebra/pdf'), [work.pk])
        self.assertEqual(self.matches('pdf/s.zebra'), [work.pk])

    def test_spaces_around_the_term_are_ignored(self):
        self.assertEqual(self.matches('s. zebra '), self.matches('s.zebra'))

    def test_characters_the_database_cannot_hold_are_dropped(self):
        self.assertEqual(self.matches('s.zebra \U0001F993'), self.matches('s.zebra'))
        for feed in ('opds', 'opdsjson'):
            r = self.client.get('/api/%s/s.zebra \U0001F993/' % feed)
            self.assertEqual(r.status_code, 200)

    def test_popular_search_is_ranked_by_wishes(self):
        for wishes, work in enumerate((self.by_subject, self.by_title, self.many_ways)):
            models.Work.objects.filter(pk=work.pk).update(num_wishes=wishes + 1)
        ranked = [self.many_ways, self.by_title, self.by_subject, self.by_author]
        for feed in ('opds', 'opdsjson'):
            body = self.client.get('/api/%s/s.zebra/?order_by=popular' % feed).content.decode()
            places = [body.index(work.title) for work in ranked]
            self.assertEqual(places, sorted(places), feed)

    def test_an_empty_search_matches_nothing(self):
        for path in ('s.', 's. ', 's.\U0001F993'):
            self.assertEqual(self.matches(path), [])

    def test_next_link_only_when_there_are_more(self):
        def body(page):
            return self.client.get('/api/opds/s.giraffe/?page=%s' % page).content.decode()
        for n in range(10):
            self.make_work('Giraffe %s' % n)
        self.assertEqual(body(0).count('<entry>'), 10)
        self.assertNotIn('Next 10', body(0))
        self.make_work('Giraffe 10')
        self.assertEqual(body(0).count('<entry>'), 10)
        self.assertIn('Next 10', body(0))
        self.assertEqual(body(1).count('<entry>'), 1)
        self.assertNotIn('Next 10', body(1))

    def test_each_feed_runs_the_search_once(self):
        for feed in ('opds', 'opdsjson'):
            with CaptureQueriesContext(connection) as queries:
                self.client.get('/api/%s/s.zebra/' % feed)
            searches = [q for q in queries.captured_queries
                        if 'zebra' in q['sql'].lower() and ' LIKE ' in q['sql'].upper()]
            self.assertEqual(len(searches), 1, feed)

class AllowedRepoTests(TestCase):
    def setUp(self):
        apimodels.AllowedRepo.objects.create(org='test',repo_name='test')
        apimodels.AllowedRepo.objects.create(org='star',repo_name='*')

    def test_urls(self):
        #good
        self.assertTrue(apimodels.repo_allowed('https://github.com/test/test/raw/master/metadata.yaml')[0])
        self.assertTrue(apimodels.repo_allowed('https://github.com/star/test/raw/master/metadata.yaml')[0])
        # bad urls
        self.assertFalse(apimodels.repo_allowed('auhf8peargp8ge')[0])
        self.assertFalse(apimodels.repo_allowed('')[0])
        self.assertFalse(apimodels.repo_allowed('http://github.com/test/test/raw/master/metadata.yaml')[0])
        self.assertFalse(apimodels.repo_allowed('https://github.com/test/test/raw/master/samples/metadata.yaml')[0])
        self.assertFalse(apimodels.repo_allowed('https://github.com/test/test/raw/branch/metadata.yaml')[0])
        self.assertFalse(apimodels.repo_allowed('https://github.com/test/test/master/metadata.yaml')[0])
        self.assertFalse(apimodels.repo_allowed('https://github.com/test/test/raw/master/metadata.json')[0])

class WebHookTests(TestCase):
    fixtures = ['initial_data.json']
    def test_travisci_webhook(self):
        """
        test of api.views.travisci_webhook
        """

        payload = json.dumps({
          "repository":{
              "id":4651401,
              "name":"Adventures-of-Huckleberry-Finn_76",
              "owner_name":"GITenberg",
              "url":"http://GITenberg.github.com/"
           },
          "status_message": "Passed",
          "type": "push"
        })

        invalid_payload = json.dumps({
          "repository":{
              "id":4651401,
              "name":"",
              "url":"http://GITenberg.github.com/"
           },
          "status_message": "Passed",
          "type": "push"
        })

        url = "/api/travisci/webhook"

        # 200 if a simple get
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)

        # 200 when we actually load a valid repo (should we use 201?)
        r = self.client.post(url, data={'payload':payload}, headers={}, allow_redirects=True)
        self.assertEqual(r.status_code, 200)

        # 400 error if we get exception when trying to load a book
        r = self.client.post(url, data={'payload':invalid_payload}, headers={}, allow_redirects=True)
        self.assertEqual(r.status_code, 400)
