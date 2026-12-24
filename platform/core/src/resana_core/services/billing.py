from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from resana_core import audit, outbox
from resana_core.errors import ProblemError, invalid, not_found
from resana_core.kit.ids import new_id
from resana_core.models import Payment, Plan, Product, Subscription, UsageKey, UsageRecord, User
from resana_core.providers.payments import PaymentError
from resana_core.runtime import Runtime
from resana_core.services import installs


def period_of(moment: datetime | None = None) -> str:
    return (moment or datetime.now(UTC)).strftime("%Y-%m")


async def product_ids(session: AsyncSession) -> list[str]:
    return list((await session.scalars(select(Product.id).order_by(Product.created_at))).all())


async def resolve_product(
    session: AsyncSession, requested: str | None, caller: str | None = None
) -> str:
    known = await product_ids(session)
    wanted = requested or caller
    if wanted:
        if wanted not in known:
            raise not_found("product")
        return wanted
    if not known:
        raise not_found("product")
    return known[0]


async def seat_limit(session: AsyncSession, org_id: str) -> int | None:
    caps: list[int] = []
    for product in await product_ids(session):
        _, plan = await subscription(session, org_id, product)
        if plan is None or "seats" not in plan.limits:
            continue
        value = plan.limits["seats"]
        if value is None:
            return None
        caps.append(int(value))
    return max(caps) if caps else None


async def default_plan(session: AsyncSession, product: str) -> Plan | None:
    return await session.scalar(
        select(Plan).where(Plan.product == product, Plan.is_default.is_(True)).limit(1)
    )


async def ensure_default_subscriptions(session: AsyncSession, org_id: str) -> None:
    products = (await session.scalars(select(Product.id))).all()
    plans = (await session.scalars(select(Plan).where(Plan.is_default.is_(True)))).all()
    by_product = {p.product: p for p in plans}
    for product in {*products, *by_product}:
        plan = by_product.get(product)
        if plan is None:
            continue
        await session.execute(
            insert(Subscription)
            .values(
                org_id=org_id, product=product, plan_id=plan.id, status="active", period="month"
            )
            .on_conflict_do_nothing()
        )


async def subscription(
    session: AsyncSession, org_id: str, product: str
) -> tuple[Subscription | None, Plan | None]:
    sub = await session.get(Subscription, (org_id, product))
    if sub is None:
        await ensure_default_subscriptions(session, org_id)
        sub = await session.get(Subscription, (org_id, product))
    if sub is None:
        return None, None
    now = datetime.now(UTC)
    if sub.current_period_end and sub.current_period_end < now and sub.status == "active":
        fallback = await default_plan(session, product)
        if fallback is not None and fallback.id != sub.plan_id:
            previous = sub.plan_id
            sub.plan_id = fallback.id
            sub.current_period_end = None
            sub.status = "active"
            await outbox.emit(
                session,
                "core.entitlement.changed",
                key=f"{org_id}:{product}",
                org_id=org_id,
                data={
                    "org_id": org_id,
                    "product": product,
                    "plan": fallback.id,
                    "previous_plan": previous,
                    "reason": "expired",
                },
            )
    return sub, await session.get(Plan, sub.plan_id)


async def limit(session: AsyncSession, org_id: str, product: str, name: str) -> int | None:
    _, plan = await subscription(session, org_id, product)
    if plan is None:
        return None
    value = plan.limits.get(name)
    return None if value is None else int(value)


async def usage(
    session: AsyncSession, org_id: str, product: str, period: str | None = None
) -> dict[str, int]:
    rows = (
        await session.scalars(
            select(UsageRecord).where(
                UsageRecord.org_id == org_id,
                UsageRecord.product == product,
                UsageRecord.period == (period or period_of()),
            )
        )
    ).all()
    return {r.unit: int(r.quantity) for r in rows}


def shaped_limits(
    plan_limits: dict[str, int | None], declared: dict[str, dict[str, str]], unlimited: int | None
) -> tuple[dict[str, int | None], list[str]]:
    """Every declared limit with the plan's value, and the flags the plan turns on.

    A count the plan leaves out or sets to null has no cap and is written as ``unlimited`` (the
    product manifest's ``unlimited_limit``: null for Kadr, -1 for Fori, Moaref and Pazira); a flag
    the plan leaves out is 0.
    """
    out: dict[str, int | None] = {}
    features: list[str] = []
    for key in sorted({*declared, *plan_limits}):
        kind = declared.get(key, {}).get("kind", "count")
        value = plan_limits.get(key)
        if kind == "flag":
            on = key in plan_limits and (value is None or value >= 1)
            out[key] = 1 if on else 0
            if on:
                features.append(key)
        else:
            out[key] = unlimited if value is None else int(value)
    return out, features


async def entitlements(session: AsyncSession, org_id: str, product: str) -> dict[str, Any]:
    """One superset every product reads: ``plan``, ``limits``, ``features`` and ``usage`` (Kadr,
    Fori, Moaref, Pazira, Niroo), ``entitlements`` and ``seats`` (Ahanroba)."""
    sub, plan = await subscription(session, org_id, product)
    if sub is None or plan is None:
        raise not_found(f"subscription for {product}")
    meta = await session.get(Product, product)
    unlimited = (meta.manifest or {}).get("unlimited_limit") if meta is not None else None
    limits, features = shaped_limits(
        plan.limits, meta.limits if meta is not None else {}, unlimited
    )
    return {
        "org_id": org_id,
        "product": product,
        "plan": plan.id.removeprefix(f"{product}-"),
        "plan_id": plan.id,
        "plan_name": {"fa": plan.name_fa, "en": plan.name_en},
        "status": sub.status,
        "current_period_end": sub.current_period_end.isoformat()
        if sub.current_period_end
        else None,
        "limits": limits,
        "features": features,
        "entitlements": limits,
        "seats": limits.get("seats", limits.get("members")),
        "usage": await usage(session, org_id, product),
        "period": period_of(),
    }


async def unit_cap(session: AsyncSession, org_id: str, product: str, unit: str) -> int | None:
    meta = await session.get(Product, product)
    keys = [k for k, spec in (meta.limits if meta else {}).items() if spec.get("unit") == unit]
    if not keys:
        return None
    _, plan = await subscription(session, org_id, product)
    if plan is None:
        return None
    values = [plan.limits.get(k) for k in keys]
    if any(v is None for v in values):
        return None
    return min(int(v) for v in values if v is not None)


async def consume(
    session: AsyncSession, *, org_id: str, product: str, unit: str, quantity: int
) -> None:
    cap = await unit_cap(session, org_id, product, unit)
    if cap is not None:
        used = (await usage(session, org_id, product)).get(unit, 0)
        if used + quantity > cap:
            raise ProblemError(
                402,
                "quota_exceeded",
                f"the monthly {unit} quota of this plan is used up",
                unit=unit,
                limit=cap,
                used=used,
            )
    await record_usage(
        session, org_id=org_id, product=product, unit=unit, quantity=quantity, key=None
    )


async def record_usage(
    session: AsyncSession, *, org_id: str, product: str, unit: str, quantity: int, key: str | None
) -> bool:
    now = datetime.now(UTC)
    if key:
        inserted = await session.execute(
            insert(UsageKey)
            .values(key=f"{org_id}:{product}:{key}", org_id=org_id, created_at=now)
            .on_conflict_do_nothing()
            .returning(UsageKey.key)
        )
        if inserted.first() is None:
            return False
    await session.execute(
        insert(UsageRecord)
        .values(
            org_id=org_id,
            product=product,
            unit=unit,
            period=period_of(now),
            quantity=quantity,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[
                UsageRecord.org_id,
                UsageRecord.product,
                UsageRecord.unit,
                UsageRecord.period,
            ],
            set_={"quantity": UsageRecord.quantity + quantity, "updated_at": now},
        )
    )
    return True


async def plans(session: AsyncSession, product: str, *, public_only: bool = True) -> list[Plan]:
    query = select(Plan).where(Plan.product == product)
    if public_only:
        query = query.where(Plan.public.is_(True))
    return list((await session.scalars(query.order_by(Plan.position))).all())


async def change_plan(
    session: AsyncSession,
    *,
    org_id: str,
    product: str,
    plan_id: str,
    actor: dict[str, str],
    period: str = "month",
    paid_until: datetime | None = None,
    source: str = "plan_change",
) -> Subscription:
    """Move the org to ``plan_id``; the product is installed for the org if it was not."""
    plan = await session.get(Plan, plan_id)
    if plan is None or plan.product != product:
        raise not_found("plan")
    sub, _ = await subscription(session, org_id, product)
    if sub is None:
        sub = Subscription(
            org_id=org_id, product=product, plan_id=plan_id, status="active", period=period
        )
        session.add(sub)
    previous = sub.plan_id
    sub.plan_id = plan_id
    sub.period = period
    sub.status = "active"
    sub.current_period_end = paid_until
    sub.changed_by = actor.get("id")
    await session.flush()
    await outbox.emit(
        session,
        "core.entitlement.changed",
        key=f"{org_id}:{product}",
        org_id=org_id,
        data={"org_id": org_id, "product": product, "plan": plan_id, "previous_plan": previous},
    )
    await outbox.emit(
        session,
        "core.subscription.changed",
        key=f"{org_id}:{product}",
        org_id=org_id,
        data={"org_id": org_id, "product": product, "plan": plan_id, "period": period},
    )
    await audit.record(
        session,
        org_id=org_id,
        product="core",
        actor=actor,
        action="subscription.changed",
        subject=f"{product}:{plan_id}",
        meta={"previous": previous},
    )
    await installs.install(session, org_id=org_id, product=product, actor=actor, source=source)
    return sub


def price_for(plan: Plan, period: str) -> int:
    return plan.price_year_irr if period == "year" else plan.price_month_irr


async def start_checkout(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    product: str,
    plan_id: str,
    period: str,
    user: User,
) -> str:
    if rt.payments is None:
        raise ProblemError(503, "payments_unavailable", "online payment is not configured")
    plan = await session.get(Plan, plan_id)
    if plan is None or plan.product != product or not plan.public:
        raise not_found("plan")
    if period not in ("month", "year"):
        raise invalid("period must be month or year", field="period")
    amount = price_for(plan, period)
    if amount <= 0:
        raise invalid("this plan does not need a payment")
    payment = Payment(
        id=new_id("pay"),
        org_id=org_id,
        product=product,
        plan_id=plan_id,
        period=period,
        amount_irr=amount,
        gateway="zarinpal",
        status="pending",
        created_by=user.id,
    )
    session.add(payment)
    await session.flush()
    try:
        request = await rt.payments.request(
            amount_irr=amount,
            description=f"{plan.name_fa} — {product}",
            callback_url=f"{rt.settings.public_url}/billing/callback/{payment.id}",
            email=user.email,
            mobile=user.phone,
        )
    except PaymentError as exc:
        payment.status = "failed"
        payment.failure = str(exc)[:500]
        raise ProblemError(
            502, "gateway_error", "the payment gateway did not accept the request"
        ) from exc
    payment.authority = request.authority
    return request.redirect_url


async def start_item_checkout(
    session: AsyncSession,
    rt: Runtime,
    *,
    org_id: str,
    product: str,
    item: str,
    amount_irr: int,
    return_url: str,
    created_by: str,
) -> Payment:
    """A one-off purchase a product prices itself (a job boost, a single hire)."""
    if rt.payments is None:
        raise ProblemError(503, "payments_unavailable", "online payment is not configured")
    if amount_irr <= 0:
        raise invalid("amount must be positive", field="amount")
    if not return_url.startswith(("https://", "http://")):
        raise invalid("return_url must be an absolute URL", field="return_url")
    payment = Payment(
        id=new_id("pay"),
        org_id=org_id,
        product=product,
        plan_id=None,
        item=item[:80],
        return_url=return_url,
        period="once",
        amount_irr=amount_irr,
        gateway="zarinpal",
        status="pending",
        created_by=created_by[:40],
    )
    session.add(payment)
    await session.flush()
    try:
        request = await rt.payments.request(
            amount_irr=amount_irr,
            description=f"{product}: {item}"[:200],
            callback_url=f"{rt.settings.public_url}/billing/callback/{payment.id}",
            email=None,
            mobile=None,
        )
    except PaymentError as exc:
        payment.status = "failed"
        payment.failure = str(exc)[:500]
        raise ProblemError(
            502, "gateway_error", "the payment gateway did not accept the request"
        ) from exc
    payment.authority = request.authority
    payment.failure = None
    return payment


def checkout_url(rt: Runtime, payment: Payment) -> str:
    if rt.payments is None or payment.authority is None:
        raise ProblemError(503, "payments_unavailable", "online payment is not configured")
    return rt.payments.pay_url(payment.authority)


async def finish_checkout(
    session: AsyncSession, rt: Runtime, *, payment_id: str, authority: str, status: str
) -> Payment:
    payment = await session.get(Payment, payment_id, with_for_update=True)
    if payment is None or payment.authority != authority:
        raise not_found("payment")
    if payment.status == "paid":
        return payment
    if status != "OK" or rt.payments is None:
        payment.status = "cancelled"
        return payment
    try:
        result = await rt.payments.verify(amount_irr=payment.amount_irr, authority=authority)
    except PaymentError as exc:
        payment.failure = str(exc)[:500]
        raise ProblemError(502, "gateway_error", "could not verify the payment") from exc
    if not result.ok:
        payment.status = "failed"
        payment.failure = f"{result.code} {result.message}"[:500]
        return payment
    now = datetime.now(UTC)
    payment.status = "paid"
    payment.reference_id = result.reference_id
    payment.card_mask = result.card_mask
    payment.verified_at = now
    if payment.plan_id is None:
        await outbox.emit(
            session,
            "core.invoice.paid",
            key=payment.id,
            org_id=payment.org_id,
            data={
                "payment_id": payment.id,
                "org_id": payment.org_id,
                "product": payment.product,
                "item": payment.item,
                "amount_irr": payment.amount_irr,
            },
        )
        await outbox.emit(
            session,
            "core.entitlement.changed",
            key=f"{payment.org_id}:{payment.product}",
            org_id=payment.org_id,
            data={
                "org_id": payment.org_id,
                "product": payment.product,
                "checkout_session_id": payment.id,
                "item": payment.item,
                "invoice_ref": f"{payment.gateway}:{payment.reference_id}",
                "reason": "purchase",
            },
        )
        await installs.install(
            session,
            org_id=payment.org_id,
            product=payment.product,
            actor={"type": "user", "id": payment.created_by},
            source="checkout",
        )
        return payment
    sub, _ = await subscription(session, payment.org_id, payment.product)
    start = (
        sub.current_period_end
        if sub
        and sub.plan_id == payment.plan_id
        and sub.current_period_end
        and sub.current_period_end > now
        else now
    )
    until = start + (timedelta(days=365) if payment.period == "year" else timedelta(days=30))
    await change_plan(
        session,
        org_id=payment.org_id,
        product=payment.product,
        plan_id=payment.plan_id,
        actor={"type": "user", "id": payment.created_by},
        period=payment.period,
        paid_until=until,
        source="checkout",
    )
    await outbox.emit(
        session,
        "core.invoice.paid",
        key=payment.id,
        org_id=payment.org_id,
        data={
            "payment_id": payment.id,
            "org_id": payment.org_id,
            "product": payment.product,
            "plan": payment.plan_id,
        },
    )
    return payment
