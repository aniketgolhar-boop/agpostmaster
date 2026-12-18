"""User subscription service: 1-hour daily free tier, ₹5/day (until 23:59:59), ₹100/month."""

import base64
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

try:
    import requests as requests_lib
except ImportError:
    requests_lib = None

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import SubscriptionPayment, UserSubscription

FREE_DAILY_LIMIT_SECONDS = 3600  # 1 hour per day
DAILY_PLAN_PRICE_INR = 5
MONTHLY_PLAN_PRICE_INR = 100
MONTHLY_PLAN_DAYS = 30
HEARTBEAT_MAX_STEP_SECONDS = 120


def _get_razorpay_credentials():
    key_id = (
        getattr(settings, "RAZORPAY_KEY_ID", "") or os.environ.get("RAZORPAY_KEY_ID", "")
    ).strip()
    key_secret = (
        getattr(settings, "RAZORPAY_KEY_SECRET", "")
        or os.environ.get("RAZORPAY_KEY_SECRET", "")
    ).strip()
    return key_id, key_secret


def _get_sub_tz():
    tz_name = getattr(settings, "SUBSCRIPTION_TIMEZONE", "Asia/Kolkata")
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("Asia/Kolkata")


def _plan_catalog():
    return [
        {
            "id": UserSubscription.PLAN_DAILY,
            "name": "Daily Unlimited Pass",
            "price_inr": DAILY_PLAN_PRICE_INR,
            "billing_label": "₹5 / day",
            "description": "Unlimited API requests & saves today until 23:59:59 IST.",
        },
        {
            "id": UserSubscription.PLAN_MONTHLY,
            "name": "1 Month Unlimited Plan",
            "price_inr": MONTHLY_PLAN_PRICE_INR,
            "billing_label": "₹100 / month",
            "description": "Unlimited access for 30 days across all workspaces.",
            "recommended": True,
        },
    ]


@transaction.atomic
def get_subscription_status(user, record_heartbeat=False):
    """Return current subscription & daily usage status, resetting free quota daily."""
    tz = _get_sub_tz()
    now_utc = timezone.now()
    local_now = now_utc.astimezone(tz)
    today = local_now.date()

    sub, created = UserSubscription.objects.select_for_update().get_or_create(
        user=user,
        defaults={
            "plan_type": UserSubscription.PLAN_FREE,
            "usage_date": today,
            "daily_seconds_used": 0,
            "last_heartbeat_at": now_utc,
        },
    )

    changed_fields = []

    if sub.usage_date != today:
        sub.usage_date = today
        sub.daily_seconds_used = 0
        sub.last_heartbeat_at = now_utc
        changed_fields.extend(["usage_date", "daily_seconds_used", "last_heartbeat_at"])

    # Expire paid plans when past plan_expires_at
    is_paid = (
        sub.plan_type in (UserSubscription.PLAN_DAILY, UserSubscription.PLAN_MONTHLY)
        and sub.plan_expires_at is not None
        and sub.plan_expires_at > now_utc
    )
    if (
        sub.plan_type in (UserSubscription.PLAN_DAILY, UserSubscription.PLAN_MONTHLY)
        and not is_paid
    ):
        sub.plan_type = UserSubscription.PLAN_FREE
        sub.plan_expires_at = None
        changed_fields.extend(["plan_type", "plan_expires_at"])

    if not is_paid and record_heartbeat and not created:
        if sub.last_heartbeat_at is not None:
            delta = int((now_utc - sub.last_heartbeat_at).total_seconds())
            if delta > 0:
                step = min(delta, HEARTBEAT_MAX_STEP_SECONDS)
                new_used = min(FREE_DAILY_LIMIT_SECONDS, sub.daily_seconds_used + step)
                if new_used != sub.daily_seconds_used:
                    sub.daily_seconds_used = new_used
                    changed_fields.append("daily_seconds_used")
        sub.last_heartbeat_at = now_utc
        changed_fields.append("last_heartbeat_at")

    if changed_fields:
        sub.save(update_fields=sorted(set(changed_fields)) + ["updated_at"])

    remaining_seconds = (
        None
        if is_paid
        else max(0, FREE_DAILY_LIMIT_SECONDS - int(sub.daily_seconds_used))
    )
    has_access = True if is_paid else (remaining_seconds > 0)

    expires_display = ""
    if is_paid and sub.plan_expires_at:
        expires_local = sub.plan_expires_at.astimezone(tz)
        expires_display = expires_local.strftime("%d %b %Y, %H:%M:%S %Z")

    payments = [
        {
            "id": p.id,
            "plan_type": p.plan_type,
            "amount_inr": p.amount_inr,
            "payment_method": p.payment_method,
            "transaction_ref": p.transaction_ref,
            "status": p.status,
            "valid_until": p.valid_until.astimezone(tz).strftime("%d %b %Y, %H:%M:%S"),
            "created_at": p.created_at.astimezone(tz).strftime("%d %b %Y, %H:%M"),
        }
        for p in SubscriptionPayment.objects.filter(user=user)[:10]
    ]

    return {
        "plan_type": sub.plan_type,
        "is_paid": is_paid,
        "has_access": has_access,
        "daily_seconds_used": int(sub.daily_seconds_used),
        "daily_limit_seconds": FREE_DAILY_LIMIT_SECONDS,
        "remaining_seconds": remaining_seconds,
        "plan_expires_at": sub.plan_expires_at.isoformat() if sub.plan_expires_at else None,
        "plan_expires_display": expires_display,
        "razorpay_enabled": all(_get_razorpay_credentials()),
        "plans": _plan_catalog(),
        "payments": payments,
    }


def compute_plan_pricing_and_expiry(plan_type, current_sub=None):
    """Return (amount_inr, valid_from, valid_until) for 'daily' or 'monthly'."""
    tz = _get_sub_tz()
    now_utc = timezone.now()
    local_now = now_utc.astimezone(tz)

    if plan_type == UserSubscription.PLAN_DAILY:
        end_of_today = datetime(
            local_now.year,
            local_now.month,
            local_now.day,
            23,
            59,
            59,
            tzinfo=tz,
        )
        return DAILY_PLAN_PRICE_INR, now_utc, end_of_today

    if plan_type == UserSubscription.PLAN_MONTHLY:
        base_start = now_utc
        if (
            current_sub is not None
            and current_sub.plan_type == UserSubscription.PLAN_MONTHLY
            and current_sub.plan_expires_at is not None
            and current_sub.plan_expires_at > now_utc
        ):
            base_start = current_sub.plan_expires_at
        return MONTHLY_PLAN_PRICE_INR, now_utc, base_start + timedelta(days=MONTHLY_PLAN_DAYS)

    raise ValueError("Invalid plan type. Choose 'daily' (5 INR) or 'monthly' (100 INR).")


@transaction.atomic
def activate_subscription_plan(user, plan_type, payment_method="upi", transaction_ref=""):
    """Activate 'daily' (₹5 until 23:59:59) or 'monthly' (₹100 for 30 days) plan."""
    tz = _get_sub_tz()
    today = timezone.now().astimezone(tz).date()
    sub, _ = UserSubscription.objects.select_for_update().get_or_create(
        user=user,
        defaults={
            "plan_type": UserSubscription.PLAN_FREE,
            "usage_date": today,
            "daily_seconds_used": 0,
            "last_heartbeat_at": timezone.now(),
        },
    )

    amount_inr, valid_from, valid_until = compute_plan_pricing_and_expiry(plan_type, sub)
    ref = (transaction_ref or "").strip() or f"AGPM-{int(valid_from.timestamp())}-{user.id}"

    SubscriptionPayment.objects.create(
        user=user,
        plan_type=plan_type,
        amount_inr=amount_inr,
        payment_method=(payment_method or "upi")[:30],
        transaction_ref=ref[:120],
        status=SubscriptionPayment.STATUS_PAID,
        valid_from=valid_from,
        valid_until=valid_until,
    )

    sub.plan_type = plan_type
    sub.plan_expires_at = valid_until
    sub.last_heartbeat_at = valid_from
    sub.save(update_fields=["plan_type", "plan_expires_at", "last_heartbeat_at", "updated_at"])

    return get_subscription_status(user, record_heartbeat=False)


@transaction.atomic
def create_razorpay_order(user, plan_type):
    """Create a Razorpay order and record a pending payment entry (never activates early)."""
    key_id, key_secret = _get_razorpay_credentials()
    if not key_id or not key_secret:
        raise ValueError(
            "Razorpay keys are not configured. Add RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to .env or Render Environment."
        )

    amount_inr, valid_from, valid_until = compute_plan_pricing_and_expiry(plan_type)

    order_payload = {
        "amount": amount_inr * 100,
        "currency": "INR",
        "receipt": f"agpm_{user.id}_{plan_type}_{int(timezone.now().timestamp())}"[:40],
        "notes": {"user_id": str(user.id), "plan_type": plan_type},
    }

    if requests_lib is not None:
        resp = requests_lib.post(
            "https://api.razorpay.com/v1/orders",
            json=order_payload,
            auth=(key_id, key_secret),
            timeout=15,
        )
        if not resp.ok:
            try:
                err_json = resp.json()
                desc = (err_json.get("error") or {}).get("description") or resp.text
            except Exception:
                desc = resp.text
            raise ValueError(f"Razorpay order creation failed ({resp.status_code}): {desc}")
        order_data = resp.json()
    else:
        auth_token = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("ascii")
        req = urllib.request.Request(
            "https://api.razorpay.com/v1/orders",
            data=json.dumps(order_payload).encode("utf-8"),
            headers={
                "Authorization": f"Basic {auth_token}",
                "Content-Type": "application/json",
                "User-Agent": "AGPostMAster/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                order_data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
            try:
                desc = (json.loads(err_body).get("error") or {}).get("description") or err_body
            except Exception:
                desc = err_body
            raise ValueError(f"Razorpay order creation failed ({exc.code}): {desc}")

    order_id = order_data["id"]
    SubscriptionPayment.objects.create(
        user=user,
        plan_type=plan_type,
        amount_inr=amount_inr,
        payment_method="razorpay",
        transaction_ref=order_id,
        status=SubscriptionPayment.STATUS_PENDING,
        valid_from=valid_from,
        valid_until=valid_until,
    )

    return {
        "mode": "razorpay",
        "key_id": key_id,
        "order_id": order_id,
        "amount_paise": order_data["amount"],
        "currency": order_data.get("currency", "INR"),
        "plan_type": plan_type,
        "amount_inr": amount_inr,
    }


def verify_razorpay_signature(order_id, payment_id, signature):
    _, key_secret = _get_razorpay_credentials()
    if not key_secret or not order_id or not payment_id or not signature:
        return False
    msg = f"{order_id}|{payment_id}".encode("utf-8")
    expected = hmac.new(key_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@transaction.atomic
def verify_and_activate_razorpay_payment(user, order_id, payment_id, signature):
    """Verify Razorpay signature against a pending server order before activating access."""
    if not verify_razorpay_signature(order_id, payment_id, signature):
        raise ValueError("Payment signature verification failed.")

    if SubscriptionPayment.objects.filter(
        transaction_ref=payment_id, status=SubscriptionPayment.STATUS_PAID
    ).exists():
        raise ValueError("This payment has already been processed.")

    pending_payment = (
        SubscriptionPayment.objects.select_for_update()
        .filter(
            user=user,
            transaction_ref=order_id,
            status=SubscriptionPayment.STATUS_PENDING,
        )
        .first()
    )
    if pending_payment is None:
        raise ValueError("Pending Razorpay order not found for this user.")

    tz = _get_sub_tz()
    today = timezone.now().astimezone(tz).date()
    sub, _ = UserSubscription.objects.select_for_update().get_or_create(
        user=user,
        defaults={
            "plan_type": UserSubscription.PLAN_FREE,
            "usage_date": today,
            "daily_seconds_used": 0,
            "last_heartbeat_at": timezone.now(),
        },
    )

    _, valid_from, valid_until = compute_plan_pricing_and_expiry(
        pending_payment.plan_type, sub
    )

    pending_payment.transaction_ref = payment_id[:120]
    pending_payment.status = SubscriptionPayment.STATUS_PAID
    pending_payment.valid_from = valid_from
    pending_payment.valid_until = valid_until
    pending_payment.save(
        update_fields=["transaction_ref", "status", "valid_from", "valid_until"]
    )

    sub.plan_type = pending_payment.plan_type
    sub.plan_expires_at = valid_until
    sub.last_heartbeat_at = valid_from
    sub.save(
        update_fields=[
            "plan_type",
            "plan_expires_at",
            "last_heartbeat_at",
            "updated_at",
        ]
    )

    return get_subscription_status(user, record_heartbeat=False)
