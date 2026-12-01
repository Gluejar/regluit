import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Exists, OuterRef, Q

import re
import requests
from regluit.core.models import Edition, Work
from regluit.core.loaders.doab import store_doab_cover
from regluit.core.loaders.doab_utils import bitstream_breaker_open
from regluit.core.management.commands.backfill_doab import jittered_sleep

to_fix = [
"20.500.12854/88675",
"20.500.12854/88677",
"20.500.12854/88678",
"20.500.12854/88679",
"20.500.12854/88680",
"20.500.12854/88681",
"20.500.12854/88683",
"20.500.12854/88686",
"20.500.12854/88687",
"20.500.12854/89178",
"20.500.12854/89252",
"20.500.12854/89255",
"20.500.12854/89257",
"20.500.12854/89260",
"20.500.12854/89265",
"20.500.12854/89441",
"20.500.12854/89490",
"20.500.12854/89496",
"20.500.12854/89498",
"20.500.12854/89514",
"20.500.12854/91350",
"20.500.12854/96212",
]
missing = [
]

class Command(BaseCommand):
    """ To repair covers, will need a new refresh_cover method"""
    help = "fix bad covers"
    
    def add_arguments(self, parser):
        parser.add_argument('doab', nargs='?', default='', help="doab to fix")
        # options for the paced 'since' mode (#1337)
        parser.add_argument('--since', help="'since' mode: DOAB works created on or after YYYY-MM-DD")
        parser.add_argument('--pause', type=float, default=10.0,
                            help="'since' mode: seconds between DOAB fetches, jittered (default 10)")
        parser.add_argument('--limit', type=int, default=0,
                            help="'since' mode: stop after this many works (default: all)")
        parser.add_argument('--dry-run', action='store_true',
                            help="'since' mode: count and list a few works, fetch nothing")

    def handle(self, doab, **options):
        if doab == 'since':
            return self.backfill_since(options)
        if doab == 'mangled':
            self.fix_mangled_covers()
        elif doab == 'list':
            for doab_id in to_fix:
                self.fix_doab_cover(doab_id)
            return True
        elif doab == 'null':
            no_cover_doab = Work.objects.filter(identifiers__type='doab').exclude(editions__cover_image__isnull=False)
            for work in no_cover_doab:
                cover_url = self.refresh_cover(work.doab)
                if cover_url:
                    for e in work.editions.all():
                        e.cover_image = cover_url
                        e.save()
                    self.stdout.write(f'added cover for {work.doab}')
        else:
            return self.fix_doab_cover(doab)
        return False

    def fix_doab_cover(self, doab):
        eds = Edition.objects.filter(cover_image__contains=doab)
    
        cover_url = self.refresh_cover(doab)
        if cover_url:
            for e in eds:
                e.cover_image = cover_url
                e.save()
                if e.cover_image_small() and e.cover_image_thumbnail():
                    self.stdout.write('fixed %s  using %s' % (doab, cover_url))
                else:
                    self.stdout.write('bad thumbnails for %s' % cover_url)
                    return False
            return True
        self.stdout.write('removing bad cover for %s' % doab)

        for e in eds:
            e.cover_image = None
            e.save()
        return False

    def fix_mangled_covers(self):
        eds = Edition.objects.filter(cover_image__contains='amazonaws.comdoab')
        for ed in eds:
            cover_url = ed.cover_image.replace('amazonaws.comdoab', 'amazonaws.com/doab')
            ed.cover_image = cover_url
            ed.save()
        self.stdout.write('fixed %s mangled covers' % eds.count())
        eds = Edition.objects.exclude(cover_image__startswith='http').filter(cover_image__regex='.')
        for ed in eds:
            ed.cover_image = ''
            ed.save()
        self.stdout.write('fixed %s file covers' % eds.count())
        fixed = 0
        for cover in missing:
            eds = Edition.objects.filter(cover_image=cover)
            for ed in eds:
                ed.cover_image = ''
                ed.save()
                fixed += 1
        self.stdout.write('fixed %s file covers' % fixed)

    def backfill_since(self, options):
        """Paced cover backfill for DOAB works created since a date (#1337).

        One work at a time, about --pause seconds apart, stopping as soon as the
        DOAB breaker opens. Works that get a cover drop out of the query, so a
        rerun carries on where the last one stopped.
        """
        if not options.get('since'):
            raise CommandError("'since' mode needs --since YYYY-MM-DD")
        try:
            since = datetime.datetime.strptime(options['since'], '%Y-%m-%d')
        except ValueError:
            raise CommandError('--since must be YYYY-MM-DD')
        # naive on purpose: settings.USE_TZ is False
        pause = options.get('pause', 10.0)
        limit = options.get('limit') or 0
        if pause <= 0:
            raise CommandError('--pause must be more than 0: this mode exists to be gentle to DOAB')
        if limit < 0:
            raise CommandError('--limit must be 0 (all) or more')

        no_cover = Q(cover_image__isnull=True) | Q(cover_image='')
        # Exists, not exclude(): both conditions must hold for the same edition
        covered_edition = Edition.objects.filter(work=OuterRef('pk')).exclude(no_cover)
        ids = list(Work.objects.filter(identifiers__type='doab', created__gte=since)
                   .filter(~Exists(covered_edition))
                   .distinct().order_by('id').values_list('id', flat=True))
        if limit:
            ids = ids[:limit]
        self.stdout.write(f'{len(ids)} DOAB works since {options["since"]} without a cover')
        if options.get('dry_run'):
            for work_id in ids[:10]:
                self.stdout.write(f'  work {work_id}')
            return False

        done = added = 0
        for work_id in ids:
            if bitstream_breaker_open():
                self.stdout.write(f'DOAB breaker is open; stopping after {done} works '
                                  f'({added} covers added). Rerun later to carry on.')
                return False
            work = Work.objects.get(id=work_id)
            cover_url, created = store_doab_cover(work.doab, redo=False)
            if cover_url:
                # one guarded UPDATE, so a cover set meanwhile is never overwritten
                work.editions.filter(no_cover).update(cover_image=cover_url)
                added += 1
            done += 1
            if bitstream_breaker_open():
                self.stdout.write(f'DOAB breaker opened; stopping after {done} works '
                                  f'({added} covers added). Rerun later to carry on.')
                return False
            if done % 50 == 0:
                self.stdout.write(f'{done}/{len(ids)} works, {added} covers added')
            # a cover already in our bucket meant no request to DOAB, so no pause
            if done < len(ids) and not (cover_url and not created):
                jittered_sleep(pause, 0.3)
        self.stdout.write(f'finished: {done} works, {added} covers added')
        return False

    def refresh_cover(self, doab):
        new_cover, created = store_doab_cover(doab, redo=True)
        return new_cover
