"""
Trace one deposit or one customer: did the payment arrive, was it recorded,
was the wallet credited, and can this customer be matched at all?

    python manage.py check_deposit 090267261027035633646017329001  # transaction_ref / wiaxy_ref
    python manage.py check_deposit 6627993933        # virtual account number
    python manage.py check_deposit 07013715767       # phone
    python manage.py check_deposit jmefe10@gmail.com # email or username
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import Q

from api.models import DepositRecord, Profile, Transaction, VirtualAccount, Wallet

User = get_user_model()
NAIRA = '₦'


def wallet_numbers(wallet_id):
    """Read wallet amounts straight from the database.

    Some old rows hold text in a number column (commission_balance has been seen
    holding 'admin deposit'), which makes Django raise TypeError while loading
    them, so read raw and convert here.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            'SELECT balance, commission_balance, total_deposit, total_purchase FROM api_wallet WHERE id = %s',
            [str(wallet_id)],
        )
        row = cursor.fetchone()
    if not row:
        return {}
    numbers, bad = {}, []
    for name, value in zip(('balance', 'commission_balance', 'total_deposit', 'total_purchase'), row):
        try:
            numbers[name] = Decimal(str(value if value not in (None, '') else '0'))
        except Exception:
            numbers[name] = None
            bad.append(f'{name}={value!r}')
    numbers['bad'] = bad
    return numbers


class Command(BaseCommand):
    help = 'Trace a deposit by reference, virtual account number, phone, email or username.'

    def add_arguments(self, parser):
        parser.add_argument('query')
        parser.add_argument('--history', type=int, default=5, help='How many recent rows to show')

    def line(self, text=''):
        self.stdout.write(text)

    def handle(self, *args, **options):
        query = options['query'].strip()
        if not query:
            raise CommandError('Give a reference, account number, phone, email or username.')
        limit = options['history']
        self.line(f'Looking up: {query}\n')

        # 1. was this payment ever recorded?
        records = list(DepositRecord.objects.filter(reference__icontains=query))
        deposits = list(
            Transaction.objects.filter(type='Deposit')
            .filter(Q(request_id__icontains=query) | Q(detail__icontains=query))
            .select_related('user')
        )
        if records or deposits:
            self.line(self.style.SUCCESS('This payment WAS processed:'))
            for record in records:
                self.line(f'  deposit record {record.reference}  {NAIRA}{record.amount:,.2f}  {record.status}  '
                          f'{record.date_and_time:%Y-%m-%d %H:%M}')
            for deposit in deposits:
                self.line(f'  transaction {deposit.request_id}  {NAIRA}{deposit.amount:,.2f}  -> '
                          f'{deposit.user.username}  {deposit.status}  {deposit.date_and_time:%Y-%m-%d %H:%M}')
        else:
            self.line(self.style.WARNING('No deposit record and no deposit transaction match this.'))

        # 2. who would a payment like this be matched to?
        digits = ''.join(ch for ch in query if ch.isdigit())
        user = None
        virtual = VirtualAccount.objects.filter(account_number=query).select_related('profile__user').first()
        if virtual:
            user = virtual.profile.user
            self.line(f'\nVirtual account {query} belongs to {user.username}')
        if user is None:
            user = User.objects.filter(Q(email__iexact=query) | Q(username__iexact=query)).first()
        if user is None and len(digits) >= 10:
            profile = Profile.objects.filter(phone__endswith=digits[-10:]).select_related('user').first()
            user = profile.user if profile else None
        if user is None and records:
            wallet_id = records[0].wallet_id
            owner = Profile.objects.filter(wallet__id=wallet_id).select_related('user').first()
            user = owner.user if owner else None

        if user is None:
            self.line(self.style.ERROR(
                '\nNo customer matches this. A payment to this account could NOT be credited automatically.'))
            return

        # 3. the customer's side
        profile = Profile.objects.filter(user=user).first()
        self.line(f'\nCustomer: {user.username}  {user.email or "no email"}  {user.first_name} {user.last_name}'.rstrip())
        if profile:
            self.line(f'  phone: {profile.phone or "none"}')
        else:
            self.line(self.style.ERROR('  profile: MISSING - deposits cannot be credited'))

        wallet_id = Wallet.objects.filter(user=profile).values_list('id', flat=True).first() if profile else None
        if wallet_id:
            numbers = wallet_numbers(wallet_id)
            balance, deposited = numbers.get('balance'), numbers.get('total_deposit')
            self.line(f'  wallet balance: {NAIRA}{balance:,.2f}' if balance is not None else '  wallet balance: unreadable')
            self.line(f'  total deposited: {NAIRA}{deposited:,.2f}' if deposited is not None else '  total deposited: unreadable')
            if numbers.get('bad'):
                self.line(self.style.ERROR(
                    f'  BAD DATA in wallet: {", ".join(numbers["bad"])} - this breaks the app for this customer'))
        else:
            self.line(self.style.ERROR('  wallet: MISSING - deposits cannot be credited'))

        accounts = list(VirtualAccount.objects.filter(profile=profile)) if profile else []
        if accounts:
            self.line('  virtual accounts:')
            for account in accounts:
                self.line(f'    {account.bank_name:<16} {account.account_number}  {account.account_name}')
        else:
            self.line(self.style.ERROR('  virtual accounts: NONE - payments cannot be matched by account number'))
            if profile and profile.account_generation_failed:
                self.line('    (account generation previously failed for this customer)')

        if wallet_id:
            self.line('\n  recent deposits:')
            recent = DepositRecord.objects.filter(wallet_id=wallet_id).order_by('-date_and_time')[:limit]
            for record in recent:
                self.line(f'    {record.date_and_time:%Y-%m-%d %H:%M}  {NAIRA}{record.amount:,.2f}  '
                          f'{record.gateway}  {record.status}  ref {record.reference}')
            if not recent:
                self.line('    none')

        self.line('\n  recent transactions:')
        for trans in Transaction.objects.filter(user=user).order_by('-date_and_time')[:limit]:
            self.line(f'    {trans.date_and_time:%Y-%m-%d %H:%M}  {trans.type:<12} {NAIRA}{trans.amount:,.2f}  '
                      f'{trans.status:<10} {(trans.detail or "")[:55]}')

        self.line('\nWhat this means:')
        if records or deposits:
            self.line('  The payment reached this server and was credited. If the customer cannot see it, check the')
            self.line('  wallet balance above and have them refresh the app.')
        else:
            self.line('  The payment never reached this server, or it arrived and was rejected.')
            self.line('  - BillStack dashboard: what status code did their webhook delivery get?')
            self.line('  - Server log: search for the payment reference around the time of payment.')
            self.line('  - The webhook is now safe to replay: re-sending it credits exactly once.')
