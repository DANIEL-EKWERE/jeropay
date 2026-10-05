"""
Find (and optionally reverse) wallet deposits that were credited more than once
by repeated BillStack webhooks.

    python manage.py find_duplicate_deposits              # report only
    python manage.py find_duplicate_deposits --days 30    # limit how far back
    python manage.py find_duplicate_deposits --fix        # reverse the extra credits
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction as db_transaction
from django.db.models import F
from django.db.models.functions import Coalesce
from django.utils import timezone

from api.models import DepositRecord, Transaction, Wallet


class Command(BaseCommand):
    help = 'Report wallet deposits credited more than once, and optionally reverse the extra credits.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=0, help='Only look at the last N days (0 = all time)')
        parser.add_argument('--fix', action='store_true', help='Reverse the extra credits (money is taken back)')
        parser.add_argument('--user', help='Limit to one username')

    def handle(self, *args, **options):
        deposits = (
            Transaction.objects.filter(type='Deposit')
            .exclude(status__iexact='failed')     # already reversed by a previous --fix run
            .select_related('user').order_by('date_and_time')
        )
        if options['days']:
            deposits = deposits.filter(date_and_time__gte=timezone.now() - timedelta(days=options['days']))
        if options['user']:
            deposits = deposits.filter(user__username=options['user'])

        # same payment reference credited more than once
        by_reference = defaultdict(list)
        for deposit in deposits:
            key = (deposit.request_id or '').strip()
            if key and key not in ('N/A', ''):
                by_reference[key].append(deposit)
        duplicates = {ref: rows for ref, rows in by_reference.items() if len(rows) > 1}

        # deposit records saved twice for one payment
        record_refs = defaultdict(int)
        for reference in DepositRecord.objects.values_list('reference', flat=True):
            if reference:
                record_refs[reference] += 1
        duplicate_records = {r: c for r, c in record_refs.items() if c > 1}

        if not duplicates and not duplicate_records:
            self.stdout.write(self.style.SUCCESS('No duplicate deposits found.'))
            return

        per_user = defaultdict(Decimal)
        self.stdout.write(self.style.WARNING(f'{len(duplicates)} payment reference(s) credited more than once:\n'))
        for reference, rows in sorted(duplicates.items()):
            extra = sum((row.amount for row in rows[1:]), Decimal('0'))
            per_user[rows[0].user] += extra
            self.stdout.write(
                f'  {reference}: {len(rows)} credits of ₦{rows[0].amount:,.2f} to {rows[0].user.username} '
                f'(extra ₦{extra:,.2f}) first {rows[0].date_and_time:%Y-%m-%d %H:%M}'
            )
        if duplicate_records:
            self.stdout.write(f'\n{len(duplicate_records)} deposit record reference(s) saved more than once.')

        self.stdout.write('\nOver-credited per customer:')
        for user, extra in sorted(per_user.items(), key=lambda kv: -kv[1]):
            wallet = Wallet.objects.filter(user__user=user).first()
            balance = wallet.balance if wallet else Decimal('0')
            self.stdout.write(f'  {user.username}: ₦{extra:,.2f} extra (wallet now ₦{balance:,.2f})')
        total = sum(per_user.values(), Decimal('0'))
        self.stdout.write(self.style.WARNING(f'\nTotal over-credited: ₦{total:,.2f}'))

        if not options['fix']:
            self.stdout.write('\nNothing was changed. Re-run with --fix to reverse the extra credits.')
            return

        self.stdout.write('\nReversing extra credits...')
        reversed_total, skipped = Decimal('0'), []
        for reference, rows in sorted(duplicates.items()):
            for row in rows[1:]:
                with db_transaction.atomic():
                    deposit = Transaction.objects.select_for_update().filter(pk=row.pk, type='Deposit').first()
                    if deposit is None or deposit.status.lower() == 'reversed':
                        continue
                    wallet = Wallet.objects.select_for_update().filter(user__user=deposit.user).first()
                    if wallet is None:
                        skipped.append(f'{deposit.user.username}: no wallet')
                        continue
                    if wallet.balance < deposit.amount:
                        skipped.append(
                            f'{deposit.user.username}: balance ₦{wallet.balance:,.2f} < ₦{deposit.amount:,.2f} ({reference})'
                        )
                        continue
                    Wallet.objects.filter(pk=wallet.pk).update(
                        balance=F('balance') - deposit.amount,
                        total_deposit=Coalesce(F('total_deposit'), Decimal('0')) - deposit.amount,
                    )
                    Transaction.objects.create(
                        user=deposit.user,
                        detail=f'Reversal of duplicate deposit {reference}',
                        network='N/A', response='Duplicate webhook reversed', request_id=reference,
                        old_balance=wallet.balance, new_balance=wallet.balance - deposit.amount,
                        phone_number='N/A', status='Success', amount=deposit.amount, type='AdminDebit',
                    )
                    deposit.status = 'Failed'
                    deposit.response = f'Duplicate webhook, reversed. {deposit.response or ""}'[:300]
                    deposit.save(update_fields=['status', 'response'])
                    reversed_total += deposit.amount

        self.stdout.write(self.style.SUCCESS(f'Reversed ₦{reversed_total:,.2f}.'))
        for note in skipped:
            self.stdout.write(self.style.ERROR(f'  skipped - {note}'))
        if skipped:
            self.stdout.write('Skipped customers have already spent the money; recover it manually if needed.')
