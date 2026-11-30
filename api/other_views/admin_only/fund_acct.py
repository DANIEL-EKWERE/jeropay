# django
from uuid import uuid4
import random
from django.contrib.auth.models import User
from django.conf import settings
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
from django.db import transaction as db_transaction, IntegrityError
from django.db.models import F
from django.db.models.functions import Coalesce

# rest framework imports
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.response import Response
from rest_framework.permissions import IsAdminUser, IsAuthenticated

from fcm_django.models import FCMDevice
from api.utils.push import send_push, make_message

# serializers
from api.other_serializers.admin.fund_account_serializer import FundUserAccountSerializer
from api.other_serializers.admin.deposit_record_serializers import DepositRecordSerializer

# models
from api.models import Profile, Wallet, DepositRecord, Transaction, VirtualAccount, ReservedAccount

import json
from django.http import JsonResponse


def create_id():
    return str(random.randint(10, 99)) + str(uuid4())


class FundCustomerAccount(GenericAPIView):
    serializer_class = FundUserAccountSerializer
    permission_classes = [IsAuthenticated, IsAdminUser]

    def put(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        if serializer.is_valid():
            vd = serializer.validated_data
            username = vd['username']
            amount = vd['amount']

            try:
                user = User.objects.get(username=username)
            except User.DoesNotExist:
                return Response({'status': 'error', 'data': 'User not found'}, status=404)

            try:
                profile = Profile.objects.get(user=user)
            except Profile.DoesNotExist:
                return Response({'status': 'error', 'data': 'No Profile found'}, status=404)

            with db_transaction.atomic():
                wallet = Wallet.objects.select_for_update().get(user=profile)
                old_balance = wallet.balance
                new_balance = old_balance + amount

                Wallet.objects.filter(user=profile).update(
                    balance=new_balance,
                    total_deposit=wallet.total_deposit + amount,
                )

                DepositRecord.objects.create(
                    wallet=wallet,
                    amount=amount,
                    gateway='Wallet Deposit from Admin',
                    status='successful',
                    reference=create_id(),
                )

                # Create a Transaction record so it shows in user history
                Transaction.objects.create(
                    user=user,
                    detail= f'Manual Account Funding of ₦{amount}',
                    network='Wallet',
                    response='N/A',
                    request_id='N/A',
                    old_balance=old_balance,
                    new_balance=new_balance,
                    phone_number='N/A',
                    status='Success',
                    amount=amount,
                    type='AdminCredit',
                )

            send_push(user, 'Wallet Funded', f'Your account has been credited with ₦{amount}. New balance: ₦{new_balance}')

            return Response(
                data={'status': 'success', 'data': f'Updated {user} balance to {new_balance}'},
                status=200,
            )

        return Response(data={'status': 'error', 'data': serializer.errors}, status=400)




class DeductCustomerAccount(GenericAPIView):
    serializer_class = FundUserAccountSerializer
    permission_classes = [IsAuthenticated, IsAdminUser]

    def put(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        if not serializer.is_valid():
            return Response({'status': 'error', 'data': serializer.errors}, status=400)

        username = serializer.validated_data['username']
        amount = serializer.validated_data['amount']

        try:
            user = User.objects.get(username=username)
        except User.DoesNotExist:
            return Response({'status': 'error', 'data': 'User not found'}, status=404)

        try:
            profile = Profile.objects.get(user=user)
        except Profile.DoesNotExist:
            return Response({'status': 'error', 'data': 'No Profile found'}, status=404)

        with db_transaction.atomic():
            wallet = Wallet.objects.select_for_update().get(user=profile)
            old_balance = wallet.balance

            if old_balance < amount:
                return Response(
                    {'status': 'error', 'data': f'Insufficient balance. Current balance: ₦{old_balance}'},
                    status=400,
                )

            new_balance = old_balance - amount
            Wallet.objects.filter(user=profile).update(balance=new_balance)

            Transaction.objects.create(
                user=user,
                detail='Admin Debit',
                network='N/A',
                response='N/A',
                request_id='N/A',
                old_balance=old_balance,
                new_balance=new_balance,
                phone_number='N/A',
                status='Success',
                amount=amount,
                type='AdminDebit',
            )

        send_push(user, 'Wallet Debited', f'₦{amount} has been deducted from your wallet. New balance: ₦{new_balance}')

        return Response(
            {'status': 'success', 'data': f'Deducted ₦{amount} from {user}. New balance: ₦{new_balance}'},
            status=200,
        )


# @require_POST
# @csrf_exempt
# def payment_webhook(request):
#     try:
#         payload = request.body
#         data = json.loads(payload)

#         reference = data["data"]["reference"]
#         amount = float(data["data"]["amount"])
#         payer_info = data["data"]["payer"]
#         payer_email = payer_info.get("email", None)

#         if DepositRecord.objects.filter(reference=reference).exists():
#             return JsonResponse({"message": "Transaction already exists."}, status=200)

#         user = User.objects.get(email__iexact=payer_email)
#         profile = Profile.objects.get(user=user)

#         with db_transaction.atomic():
#             wallet = Wallet.objects.select_for_update().get(user=profile)
#             old_balance = wallet.balance
#             new_balance = old_balance + amount

#             Wallet.objects.filter(user=profile).update(balance=new_balance)

#             DepositRecord.objects.create(
#                 wallet=wallet,
#                 amount=amount,
#                 gateway='Wallet Transfer Deposit (Webhook)',
#                 status='successful',
#                 reference=reference,
#             )

#             Transaction.objects.create(
#                 user=user,
#                 detail='Wallet Funding via Transfer',
#                 network='N/A',
#                 response='N/A',
#                 request_id=reference,
#                 old_balance=old_balance,
#                 new_balance=new_balance,
#                 phone_number='N/A',
#                 status='Success',
#                 amount=amount,
#                 type='Deposit',
#             )

#         # Send FCM notification
#         try:
#             devices = FCMDevice.objects.filter(user=user)
#             if devices.exists():
#                 devices.send_message(
#                     Message(
#                         notification=Notification(
#                             title='Wallet Funded',
#                             body=f'Your wallet has been credited with ₦{amount}',
#                         )
#                     ),
#                     app=settings.FCM_DJANGO_SETTINGS['DEFAULT_FIREBASE_APP'],
#                 )
#         except Exception as e:
#             print(f'FCM notification failed: {e}')

#         return JsonResponse(
#             {"message": "success", "data": f"Updated {user.email}'s balance to {new_balance}"},
#             status=200,
#         )

#     except User.DoesNotExist:
#         return JsonResponse({"message": "User not found."}, status=404)
#     except Profile.DoesNotExist:
#         return JsonResponse({"message": "Profile not found."}, status=404)
#     except Wallet.DoesNotExist:
#         return JsonResponse({"message": "Wallet not found."}, status=404)
#     except Exception as e:
#         return JsonResponse({"message": f"An error occurred: {str(e)}"}, status=500)

import logging
import json
from decimal import Decimal
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

logger = logging.getLogger(__name__)

@csrf_exempt
def payment_webhook(request):
    # BillStack health-checks this URL with a GET. Answer 200 so their dashboard
    # sees it as healthy; payments are only ever processed on POST.
    if request.method in ('GET', 'HEAD'):
        return JsonResponse({"status": "ok", "message": "JeroPay payment webhook is live"}, status=200)
    if request.method != 'POST':
        return JsonResponse({"message": "Method not allowed"}, status=405)

    try:
        # Log raw request data for debugging
        logger.info("=== BILLSTACK WEBHOOK DEBUG START ===")
        logger.info(f"Request method: {request.method}")
        logger.info(f"Content-Type: {request.content_type}")
        logger.info(f"Raw body: {request.body}")
        
        # Parse the request payload
        payload = request.body
        
        # Check if payload is empty
        if not payload:
            logger.error("Empty payload received")
            return JsonResponse({"message": "Empty payload"}, status=400)
        
        # Try to parse JSON
        try:
            data = json.loads(payload)
            logger.info(f"Parsed JSON: {json.dumps(data, indent=2)}")
        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error: {str(e)}")
            return JsonResponse({"message": "Invalid JSON payload"}, status=400)
        
        # Verify this is a BillStack payment notification
        if data.get("event") != "PAYMENT_NOTIFICATION":
            logger.error(f"Unknown event type: {data.get('event')}")
            return JsonResponse({"message": "Unknown event type"}, status=400)
        
        # Check if required keys exist
        if "data" not in data:
            logger.error(f"Missing 'data' key in payload")
            return JsonResponse({"message": "Missing 'data' key in payload"}, status=400)
        
        webhook_data = data["data"]
        
        # Extract BillStack-specific data based on your actual response structure
        try:
            # Debug: Log the structure of webhook_data
            logger.info(f"webhook_data type: {type(webhook_data)}")
            logger.info(f"webhook_data keys: {list(webhook_data.keys()) if isinstance(webhook_data, dict) else 'Not a dict'}")
            
            reference = webhook_data["reference"]  # R-CFMYTEPGQJ
            merchant_reference = webhook_data["merchant_reference"]  # sna09036507421
            wiaxy_ref = webhook_data["wiaxy_ref"]  # 100004250611101004134551029602
            transaction_ref = webhook_data["transaction_ref"]  # Same as wiaxy_ref
            amount = float(webhook_data["amount"])  # 6750
            created_at = webhook_data["created_at"]  # 2025-06-11 10:10:11
            
            # Account information - Handle potential list
            account_info = webhook_data["account"]
            logger.info(f"account_info type: {type(account_info)}")
            
            if isinstance(account_info, list):
                logger.info("account_info is a list, taking first item")
                account_info = account_info[0] if len(account_info) > 0 else {}
            elif not isinstance(account_info, dict):
                logger.error(f"account_info is neither list nor dict: {type(account_info)}")
                account_info = {}
            
            account_number = account_info.get("account_number", "")
            account_name = account_info.get("account_name", "")
            bank_name = account_info.get("bank_name", "")
            
            # Payer information - Handle as list
            payer_info = webhook_data["payer"]
            logger.info(f"payer_info type: {type(payer_info)}")
            logger.info(f"payer_info content: {payer_info}")
            
            if isinstance(payer_info, list):
                logger.info("payer_info is a list, taking first item")
                payer_info = payer_info[0] if len(payer_info) > 0 else {}
            elif not isinstance(payer_info, dict):
                logger.error(f"payer_info is neither list nor dict: {type(payer_info)}")
                payer_info = {}
                
            payer_account_number = payer_info.get("account_number", "")
            payer_account_name = payer_info.get("account_name", "")
            
            # Customer information - Handle potential list
            customer_info = webhook_data["customer"]
            logger.info(f"customer_info type: {type(customer_info)}")
            
            if isinstance(customer_info, list):
                logger.info("customer_info is a list, taking first item")
                customer_info = customer_info[0] if len(customer_info) > 0 else {}
            elif not isinstance(customer_info, dict):
                logger.error(f"customer_info is neither list nor dict: {type(customer_info)}")
                customer_info = {}
                
            customer_first_name = customer_info.get("firstName", "").strip()
            customer_last_name = customer_info.get("lastName", "").strip()
            customer_email = customer_info.get("email", "").strip()
            
            logger.info(f"BillStack Transaction - Ref: {reference}, Amount: {amount}")
            logger.info(f"Account: {account_name} ({account_number})")
            logger.info(f"Customer: {customer_first_name} {customer_last_name} ({customer_email})")
            
        except KeyError as e:
            logger.error(f"Missing required field in BillStack payload: {e}")
            return JsonResponse({"message": f"Missing field: {e}"}, status=400)
        except (ValueError, TypeError) as e:
            logger.error(f"Data conversion error: {e}")
            logger.error(f"webhook_data: {webhook_data}")
            return JsonResponse({"message": f"Invalid data format: {e}"}, status=400)
        
        # One payment = one deposit, however many times BillStack sends it.
        # transaction_ref / wiaxy_ref identify the payment. 'reference' (R-...)
        # identifies the customer's reserved account and is the same on every
        # deposit they make, so it must never be used as the payment key.
        known_keys = list(dict.fromkeys(str(k).strip() for k in (transaction_ref, wiaxy_ref) if k and str(k).strip()))
        if not known_keys:
            logger.error(f"Payment on account reference {reference} has no transaction_ref/wiaxy_ref; not crediting")
            return JsonResponse({"message": "Missing transaction reference"}, status=400)
        payment_key = known_keys[0]
        if DepositRecord.objects.filter(reference__in=known_keys).exists():
            logger.info(f"Payment {payment_key} already processed, ignoring repeat webhook")
            return JsonResponse({"message": "Transaction already processed"}, status=200)
        
        # Find the customer. The virtual account that received the money is the
        # only reliable key, so it is tried first. Name matching is last and only
        # when exactly one account matches, otherwise money could land in the
        # wrong wallet when two customers share a name.
        user = None

        if account_number:
            virtual = VirtualAccount.objects.filter(account_number=str(account_number).strip()).select_related('profile__user').first()
            if virtual:
                user = virtual.profile.user
                logger.info(f"Found user by virtual account {account_number}: {user.username}")
            else:
                reserved = ReservedAccount.objects.filter(
                    reservedaccountNumber=str(account_number).strip()
                ).select_related('user').first()
                if reserved:
                    user = reserved.user
                    logger.info(f"Found user by reserved account {account_number}: {user.username}")

        if not user and customer_email:
            user = User.objects.filter(email__iexact=customer_email).first()
            if user:
                logger.info(f"Found user by customer email: {customer_email}")

        if not user and merchant_reference:
            # merchant_reference looks like 'sna08031234567' or 'sna08031234567-PALMPAY'
            cleaned = str(merchant_reference).strip()
            phone = ''.join(ch for ch in cleaned.split('-')[0] if ch.isdigit())
            if '@' in cleaned:
                user = User.objects.filter(email__iexact=cleaned).first()
            if not user:
                user = User.objects.filter(username__iexact=cleaned).first()
            if not user and len(phone) >= 10:
                profile_match = Profile.objects.filter(phone__endswith=phone[-10:]).select_related('user').first()
                user = profile_match.user if profile_match else None
            if user:
                logger.info(f"Found user by merchant reference {merchant_reference}: {user.username}")

        if not user and customer_first_name and customer_last_name:
            matches = User.objects.filter(first_name__iexact=customer_first_name, last_name__iexact=customer_last_name)[:2]
            if len(matches) == 1:
                user = matches[0]
                logger.info(f"Found user by customer name: {user.username}")
            elif len(matches) > 1:
                logger.error(f"Several customers named {customer_first_name} {customer_last_name}; not crediting anyone")

        if not user:
            logger.error(
                f"No user found. account={account_number} email={customer_email} "
                f"name={customer_first_name} {customer_last_name} merchant_ref={merchant_reference}"
            )
            return JsonResponse({
                "message": "User not found",
                "account_number": account_number,
                "customer_email": customer_email,
                "customer_name": f"{customer_first_name} {customer_last_name}",
                "merchant_reference": merchant_reference,
            }, status=404)

        # Get user's profile and wallet
        try:
            profile = Profile.objects.get(user=user)
            wallet = Wallet.objects.get(user=profile)
        except Profile.DoesNotExist:
            logger.error(f"Profile not found for user: {user.email}")
            return JsonResponse({"message": "Profile not found"}, status=404)
        except Wallet.DoesNotExist:
            logger.error(f"Wallet not found for user: {user.email}")
            return JsonResponse({"message": "Wallet not found"}, status=404)
        
        # Fee and amounts
        original_amount = Decimal(str(amount))
        processing_fee = (original_amount * Decimal('0.01')).quantize(Decimal('0.01'))
        amount_after_fee = original_amount - processing_fee

        # Credit once, atomically. The wallet row is locked so two copies of the
        # same webhook cannot both credit it, and the deposit record is written in
        # the SAME transaction as the credit - if anything fails afterwards the
        # credit is rolled back instead of being repeated on the next retry.
        with db_transaction.atomic():
            locked_wallet = Wallet.objects.select_for_update().get(pk=wallet.pk)

            deposit, created = DepositRecord.objects.get_or_create(
                reference=payment_key,
                defaults={
                    'wallet': locked_wallet,
                    'amount': amount_after_fee,
                    'gateway': 'BillStack Bank Transfer',
                    'status': 'successful',
                },
            )
            if not created:
                logger.info(f"Payment {payment_key} already recorded, nothing credited")
                return JsonResponse({"message": "Transaction already processed"}, status=200)

            old_balance = Decimal(str(locked_wallet.balance or 0))
            new_balance = old_balance + amount_after_fee

            Wallet.objects.filter(pk=locked_wallet.pk).update(
                balance=F('balance') + amount_after_fee,
                total_deposit=Coalesce(F('total_deposit'), Decimal('0')) + amount_after_fee,
            )

            Transaction.objects.create(
                user=user,
                detail=f'Bank Transfer from {customer_first_name} {customer_last_name} via {bank_name} (Fee: {processing_fee})'[:300],
                network=str(bank_name)[:300],
                response='Successful',
                request_id=payment_key,
                old_balance=old_balance,
                new_balance=new_balance,
                phone_number='N/A',
                status='success',
                amount=amount_after_fee,
                type='Deposit',
            )

        logger.info(f"Credited {user.email} with {amount_after_fee} for payment {payment_key}")
        send_push(user, 'Wallet Funded', f'Your wallet has been credited with \u20a6{amount_after_fee:,.2f}')

        return JsonResponse({
            "message": "success",
            "reference": payment_key,
            "original_amount": float(original_amount),
            "processing_fee": float(processing_fee),
            "amount_credited": float(amount_after_fee),
            "new_balance": float(new_balance),
            "customer_email": customer_email,
        }, status=200)


    except json.JSONDecodeError as e:
        logger.error(f"JSON decode error: {str(e)}")
        return JsonResponse({"message": "Invalid JSON payload"}, status=400)
    
    except IntegrityError:
        # another copy of the same webhook saved the deposit first
        logger.info("Duplicate BillStack webhook ignored (reference already saved)")
        return JsonResponse({"message": "Transaction already processed"}, status=200)

    except Exception as e:
        logger.error(f"Unexpected BillStack webhook error: {str(e)}", exc_info=True)
        return JsonResponse({"message": f"An error occurred: {str(e)}"}, status=500)


class DisplayDepositRecordsView(ListAPIView):
    serializer_class = DepositRecordSerializer
    queryset = DepositRecord.objects.all()


class DisplayDepositRecordsPerUserView(ListAPIView):
    serializer_class = DepositRecordSerializer
    permission_classes = [IsAuthenticated, IsAdminUser]
    queryset = DepositRecord.objects.all()
    lookup_field = 'id'

    def get_queryset(self):
        return DepositRecord.objects.filter(id=self.kwargs['id']).order_by('amount')
