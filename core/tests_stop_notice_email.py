"""Tests for `manage.py stop_notice_email` (#1322)."""
from io import StringIO

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from notification import models as notification
from notification.models import NoticeSetting, NoticeType


class StopNoticeEmailTests(TestCase):
    def setUp(self):
        # default=2 means email is on unless the user turns it off
        self.t1 = NoticeType.objects.create(label='cc_test_one', display='one', description='one', default=2)
        self.t2 = NoticeType.objects.create(label='cc_test_two', display='two', description='two', default=2)
        self.bouncing = User.objects.create_user('bouncer', 'Bounce@Example.org', 'x')
        self.other = User.objects.create_user('other', 'other@example.org', 'x')
        # the app's own notice types exist too (created by migrations)
        self.n = NoticeType.objects.count()
        self.n_on = NoticeType.objects.filter(default__gte=2).count()  # on by default for email

    def run_cmd(self, *args):
        out = StringIO()
        call_command('stop_notice_email', *args, stdout=out)
        return out.getvalue()

    def email_on(self, user, notice_type):
        return notification.should_send(user, notice_type, '1')

    def test_apply_stops_notice_email_and_keeps_site_notice(self):
        notification.send_now([self.bouncing], 'cc_test_one')
        self.assertEqual(len(mail.outbox), 1)

        out = self.run_cmd('bounce@example.org', '--apply')
        self.assertIn(f'turned off email for all {self.n} notice types ({self.n_on} were on)', out)

        mail.outbox = []
        notification.send_now([self.bouncing, self.other], 'cc_test_one')
        self.assertEqual([m.to for m in mail.outbox], [['other@example.org']])
        # the on-site notice is still created
        self.assertEqual(notification.Notice.objects.filter(recipient=self.bouncing).count(), 2)

    def test_existing_settings_are_switched_off_and_others_untouched(self):
        NoticeSetting.objects.create(user=self.bouncing, notice_type=self.t1, medium='1', send=True)
        NoticeSetting.objects.create(user=self.other, notice_type=self.t1, medium='1', send=True)
        self.run_cmd('bounce@example.org', '--apply')
        self.assertFalse(self.email_on(self.bouncing, self.t1))
        self.assertFalse(self.email_on(self.bouncing, self.t2))
        self.assertTrue(self.email_on(self.other, self.t1))

    def test_dry_run_changes_nothing(self):
        out = self.run_cmd('bounce@example.org')
        self.assertIn(f'would turn off email for all {self.n} notice types ({self.n_on} were on)', out)
        self.assertIn('dry run', out)
        self.assertFalse(NoticeSetting.objects.filter(user=self.bouncing).exists())

    def test_rerun_reports_nothing_left(self):
        self.run_cmd('bounce@example.org', '--apply')
        out = self.run_cmd('bounce@example.org', '--apply')
        self.assertIn('(0 were on)', out)

    def test_every_user_with_the_address(self):
        twin = User.objects.create_user('twin', 'bounce@example.org', 'x')
        self.run_cmd('BOUNCE@example.org', '--apply')
        self.assertFalse(self.email_on(self.bouncing, self.t1))
        self.assertFalse(self.email_on(twin, self.t1))

    def test_unknown_address_is_reported(self):
        out = self.run_cmd('nobody@example.org', '--apply')
        self.assertIn('nobody@example.org: no user has this address', out)

    def test_default_off_type_is_not_counted_as_on(self):
        NoticeType.objects.create(label='cc_test_quiet', display='q', description='q', default=1)
        out = self.run_cmd('bounce@example.org')
        self.assertIn(f'all {self.n + 1} notice types ({self.n_on} were on)', out)

    def test_turning_one_type_back_on_restores_its_email(self):
        self.run_cmd('bounce@example.org', '--apply')
        NoticeSetting.objects.filter(user=self.bouncing, notice_type=self.t1, medium='1').update(send=True)
        notification.send_now([self.bouncing], 'cc_test_one')
        notification.send_now([self.bouncing], 'cc_test_two')
        self.assertEqual(len(mail.outbox), 1)

    def test_blank_address_never_matches_users_without_email(self):
        no_email = User.objects.create_user('noemail', '', 'x')
        for bad in ('', '   ', 'not-an-address'):
            with self.assertRaises(CommandError):
                self.run_cmd(bad, '--apply')
        self.assertFalse(NoticeSetting.objects.filter(user=no_email).exists())

    def test_bad_arguments(self):
        with self.assertRaises(CommandError):
            self.run_cmd()
