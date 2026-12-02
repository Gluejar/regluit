"""Tests for `manage.py fix_covers since` (paced DOAB cover backfill, #1337).

store_doab_cover, the DOAB breaker and the sleep are stubbed: no network.
"""
import datetime
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from regluit.core.models import Edition, Identifier, Work

CMD = 'regluit.core.management.commands.fix_covers'


def make_work(doab_id, created, cover_image=None):
    work = Work.objects.create(title=doab_id, language='en')
    edition = Edition.objects.create(title=doab_id, work=work, cover_image=cover_image)
    Identifier.objects.create(type='doab', value=doab_id, work=work, edition=edition)
    # created is auto_now_add, so set it after the fact
    Work.objects.filter(id=work.id).update(created=created)
    return work


def url_for(doab_id):
    return 'https://example.org/doab/' + doab_id


class FixCoversSinceTests(TestCase):
    def setUp(self):
        self.old = make_work('20.500.12854/1', datetime.datetime(2026, 5, 1))
        self.new_bare = make_work('20.500.12854/2', datetime.datetime(2026, 7, 1))
        self.new_empty = make_work('20.500.12854/3', datetime.datetime(2026, 8, 1),
                                   cover_image='')
        self.new_covered = make_work('20.500.12854/4', datetime.datetime(2026, 9, 1),
                                     cover_image='https://example.org/existing.jpg')

        patches = {
            'store': mock.patch(CMD + '.store_doab_cover',
                                side_effect=lambda doab_id, redo=False: (url_for(doab_id), True)),
            'breaker': mock.patch(CMD + '.bitstream_breaker_open', return_value=False),
            'sleep': mock.patch(CMD + '.jittered_sleep'),
        }
        self.mocks = {}
        for name, p in patches.items():
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)

    def run_cmd(self, *args):
        out = StringIO()
        call_command('fix_covers', 'since', *args, stdout=out)
        return out.getvalue()

    def fetched(self):
        return [c.args[0] for c in self.mocks['store'].call_args_list]

    def test_picks_only_recent_coverless_works(self):
        self.run_cmd('--since', '2026-06-01')
        self.assertEqual(self.fetched(), ['20.500.12854/2', '20.500.12854/3'])
        for work in (self.new_bare, self.new_empty):
            self.assertEqual(work.editions.get().cover_image, url_for(work.doab))
        self.assertIsNone(self.old.editions.get().cover_image)
        self.assertEqual(self.new_covered.editions.get().cover_image, 'https://example.org/existing.jpg')
        for call in self.mocks['store'].call_args_list:
            self.assertEqual(call.kwargs, {'redo': False})

    def test_pauses_between_fetches_only(self):
        self.run_cmd('--since', '2026-06-01', '--pause', '7')
        # two works, so one pause between them and none after the last
        self.mocks['sleep'].assert_called_once_with(7.0, 0.3)

    def test_no_pause_when_cover_already_stored(self):
        self.mocks['store'].side_effect = lambda doab_id, redo=False: (url_for(doab_id), False)
        self.run_cmd('--since', '2026-06-01')
        self.mocks['sleep'].assert_not_called()

    def test_stops_when_breaker_is_open(self):
        self.mocks['breaker'].return_value = True
        out = self.run_cmd('--since', '2026-06-01')
        self.mocks['store'].assert_not_called()
        self.assertIn('breaker is open; stopping after 0 works', out)

    def test_stops_at_once_when_a_fetch_opens_the_breaker(self):
        # checks: before work 1, after work 1 (now open)
        self.mocks['breaker'].side_effect = [False, True]
        out = self.run_cmd('--since', '2026-06-01')
        self.assertEqual(self.fetched(), ['20.500.12854/2'])
        self.mocks['sleep'].assert_not_called()
        self.assertIn('breaker opened; stopping after 1 works', out)
        self.assertIn(self.new_empty.editions.get().cover_image, ('', None))

    def test_skips_work_when_any_edition_has_a_cover(self):
        # Codex's case: one edition with '' and another with a real cover
        Edition.objects.create(title='second', work=self.new_empty,
                               cover_image='https://example.org/other.jpg')
        self.run_cmd('--since', '2026-06-01')
        self.assertEqual(self.fetched(), ['20.500.12854/2'])

    def test_failed_fetches_still_pause(self):
        self.mocks['store'].side_effect = lambda doab_id, redo=False: (None, False)
        self.run_cmd('--since', '2026-06-01')
        self.mocks['sleep'].assert_called_once_with(10.0, 0.3)

    def test_rejects_no_pause_and_negative_limit(self):
        for args in (('--pause', '0'), ('--pause', '-1'), ('--limit', '-1')):
            with self.assertRaises(CommandError):
                self.run_cmd('--since', '2026-06-01', *args)
        self.mocks['store'].assert_not_called()

    def test_rerun_carries_on(self):
        self.mocks['breaker'].side_effect = [False, True]
        self.run_cmd('--since', '2026-06-01')
        self.mocks['breaker'].side_effect = None
        self.mocks['breaker'].return_value = False
        self.mocks['store'].reset_mock()
        self.run_cmd('--since', '2026-06-01')
        self.assertEqual(self.fetched(), ['20.500.12854/3'])

    def test_limit(self):
        self.run_cmd('--since', '2026-06-01', '--limit', '1')
        self.assertEqual(self.fetched(), ['20.500.12854/2'])

    def test_failed_fetch_leaves_edition_alone(self):
        self.mocks['store'].side_effect = lambda doab_id, redo=False: (None, False)
        out = self.run_cmd('--since', '2026-06-01')
        self.assertIsNone(self.new_bare.editions.get().cover_image)
        self.assertIn('finished: 2 works, 0 covers added', out)

    def test_dry_run_makes_no_calls(self):
        out = self.run_cmd('--since', '2026-06-01', '--dry-run')
        self.mocks['store'].assert_not_called()
        self.mocks['sleep'].assert_not_called()
        self.assertIn('2 DOAB works since 2026-06-01 without a cover', out)

    def test_since_is_required_and_checked(self):
        with self.assertRaises(CommandError):
            self.run_cmd()
        with self.assertRaises(CommandError):
            self.run_cmd('--since', 'June')
