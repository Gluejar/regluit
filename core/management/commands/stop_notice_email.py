"""Turn off notice emails for given addresses (#1322).

When a notice to an address bounces (for example because Amazon SES has put
it on the account's suppression list), every later notice to it bounces too,
and each bounce lands in the notices mailbox. This switches email off for
every notice type for the users with that address: the same effect as the
user unticking every "email me about..." box on their notification settings
page. Notices are still saved on the site, and the user or staff can turn
email back on (NoticeSetting in the admin).

    manage.py stop_notice_email ADDRESS [ADDRESS ...]          # dry run
    manage.py stop_notice_email ADDRESS [ADDRESS ...] --apply  # make the change

Limit: it covers the notice types that exist when it runs. A notice type
added later starts from its own default for these users; rerun the command
after adding one.
"""
import logging
import re

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from notification.models import NOTICE_MEDIA_DEFAULTS, NoticeSetting, NoticeType

logger = logging.getLogger(__name__)

EMAIL = "1"  # django-notification's medium code for email
EMAIL_SHAPE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class Command(BaseCommand):
    help = "Turn off notice emails for users with the given addresses (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('addresses', nargs='*', help="email addresses, as in the bounce mail")
        parser.add_argument('--apply', action='store_true', help="make the change (default: dry run)")

    def handle(self, *args, **options):
        addresses = [a.strip() for a in options['addresses']]
        if not addresses:
            raise CommandError('give at least one address')
        bad = [a for a in addresses if not EMAIL_SHAPE.match(a)]
        if bad:
            # a blank address would match every account without an email
            raise CommandError(f'not an email address: {bad!r}')

        notice_types = list(NoticeType.objects.all())
        apply = options['apply']
        for address in addresses:
            users = list(User.objects.filter(email__iexact=address).order_by('id'))
            if not users:
                self.stdout.write(f'{address}: no user has this address')
                continue
            for user in users:
                changed = self.mute(user, notice_types, apply)
                verb = 'turned off' if apply else 'would turn off'
                self.stdout.write(f'{address}: user {user.id} ({user.username}): {verb} email '
                                  f'for all {len(notice_types)} notice types ({changed} were on)')
                if apply and changed:
                    logger.info('stop_notice_email: email notices off for user %s (%s types)',
                                user.id, changed)
        if not apply:
            self.stdout.write('dry run: nothing changed; add --apply to make the change')

    def mute(self, user, notice_types, apply):
        """Write an explicit "email off" for every notice type (if apply).

        Returns how many types would have emailed this user: an existing
        setting that is on, or no setting and a type whose default is on
        (the same rule as notification.get_notification_setting).
        """
        existing = {s.notice_type_id: s.send for s in
                    NoticeSetting.objects.filter(user=user, medium=EMAIL)}
        was_on = sum(1 for nt in notice_types
                     if existing.get(nt.id, NOTICE_MEDIA_DEFAULTS[EMAIL] <= nt.default))
        if apply:
            with transaction.atomic():
                for nt in notice_types:
                    if existing.get(nt.id) is not False:
                        NoticeSetting.objects.update_or_create(
                            user=user, notice_type=nt, medium=EMAIL, defaults={'send': False})
        return was_on
