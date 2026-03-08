from datetime import datetime
from decimal import Decimal
from random import randint

from bot.database.models import User, ItemValues, Goods, BoughtGoods, Payments, Operations
from bot.database import Database
from bot.misc import EnvKeys
from bot.logger_mesh import logger


def buy_item_transaction(telegram_id: int, item_name: str) -> tuple[bool, str, dict | None]:
    """
    Complete transactional purchase of goods with checks and locks.
    Returns: (success, message, purchase_data)
    """
    with Database().session() as s:
        try:
            # 1. Lock the user to check balance
            user = s.query(User).filter(
                User.telegram_id == telegram_id
            ).with_for_update().one_or_none()

            if not user:
                s.rollback()
                return False, "user_not_found", None

            # 2. Get product info
            goods = s.query(Goods).filter(
                Goods.name == item_name
            ).with_for_update().one_or_none()

            if not goods:
                s.rollback()
                return False, "item_not_found", None

            price = Decimal(str(goods.price))

            # 3. Check balance
            if user.balance < price:
                s.rollback()
                return False, "insufficient_funds", None

            # 4. Get and lock a stock item
            item_value = s.query(ItemValues).filter(
                ItemValues.item_name == item_name
            ).with_for_update(skip_locked=True).first()

            if not item_value:
                s.rollback()
                return False, "out_of_stock", None

            # 5. If not infinite, remove the stock item
            if not item_value.is_infinity:
                s.delete(item_value)

            # 6. Deduct from balance
            user.balance -= price

            # 7. Create purchase record
            unique_id = randint(1_000_000_000, 9_999_999_999)
            bought_item = BoughtGoods(
                name=item_name,
                value=item_value.value,
                price=price,
                buyer_id=telegram_id,
                bought_datetime=datetime.now(),
                unique_id=unique_id
            )
            s.add(bought_item)

            # 8. Flush to detect any DB errors before commit
            s.flush()

            logger.info(
                f"Purchase recorded: user={telegram_id}, item={item_name}, "
                f"price={price}, unique_id={unique_id}"
            )

            # Context manager will commit on exit
            return True, "success", {
                "item_name": item_name,
                "value": item_value.value,
                "price": float(price),
                "new_balance": float(user.balance),
                "unique_id": str(unique_id)
            }

        except Exception as e:
            s.rollback()
            logger.error(f"Purchase transaction error: {e}", exc_info=True)
            return False, f"transaction_error: {str(e)}", None


def process_payment_with_referral(
        user_id: int,
        amount: Decimal,
        provider: str,
        external_id: str,
        referral_percent: int = 0
) -> tuple[bool, str]:
    """
    Processing a payment with a referral bonus in one transaction.
    Returns (success, message)
    """

    with Database().session() as s:
        try:
            # 1. Check idempotency
            existing_payment = s.query(Payments).filter(
                Payments.provider == provider,
                Payments.external_id == external_id
            ).with_for_update().first()

            if existing_payment:
                if existing_payment.status == "succeeded":
                    s.rollback()
                    return False, "already_processed"
                existing_payment.status = "succeeded"
            else:
                # Create new payment record
                payment = Payments(
                    provider=provider,
                    external_id=external_id,
                    user_id=user_id,
                    amount=amount,
                    currency=EnvKeys.PAY_CURRENCY,
                    status="succeeded"
                )
                s.add(payment)

            # 2. Update user balance
            user = s.query(User).filter(
                User.telegram_id == user_id
            ).with_for_update().one()

            user.balance += amount

            # 3. Create operation record
            operation = Operations(
                user_id=user_id,
                operation_value=amount,
                operation_time=datetime.now()
            )
            s.add(operation)

            # 4. Process referral bonus
            if referral_percent > 0 and user.referral_id:
                referral_amount = (Decimal(referral_percent) / Decimal(100)) * amount

                if referral_amount > 0:
                    referrer = s.query(User).filter(
                        User.telegram_id == user.referral_id
                    ).with_for_update().one_or_none()

                    if referrer:
                        referrer.balance += referral_amount

                        from bot.database.models import ReferralEarnings
                        earning = ReferralEarnings(
                            referrer_id=user.referral_id,
                            referral_id=user_id,
                            amount=referral_amount,
                            original_amount=amount
                        )
                        s.add(earning)

            # Flush to detect errors before context manager commits
            s.flush()

            logger.info(
                f"Payment recorded: user={user_id}, amount={amount}, "
                f"provider={provider}, external_id={external_id}"
            )

            # Context manager will commit on exit
            return True, "success"

        except Exception as e:
            s.rollback()
            logger.error(f"Payment transaction error: {e}", exc_info=True)
            return False, f"error: {str(e)}"
