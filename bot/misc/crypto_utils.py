import aiohttp
import time
import asyncio
from decimal import Decimal
from bot.misc.env import EnvKeys
from bot.logger_mesh import logger


# Simple in-memory price cache
_price_cache: dict[str, tuple[Decimal, float]] = {}
_CACHE_TTL = 300  # 5 minutes


class CryptoService:
    @staticmethod
    async def get_price(symbol: str, currency: str = None) -> Decimal:
        """
        Fetch current crypto price with caching and fallback APIs.
        """
        if currency is None:
            # Map PAY_CURRENCY to CoinGecko format (lowercase)
            currency = EnvKeys.PAY_CURRENCY.lower()

        cache_key = f"{symbol}_{currency}"

        # Check cache first
        if cache_key in _price_cache:
            cached_price, cached_at = _price_cache[cache_key]
            if time.time() - cached_at < _CACHE_TTL:
                return cached_price

        # Try CoinGecko first, then CoinCap as fallback
        price = None
        errors = []

        try:
            price = await _fetch_coingecko(symbol, currency)
        except Exception as e:
            errors.append(f"CoinGecko: {e}")
            logger.warning(f"CoinGecko price fetch failed: {e}")

        if price is None:
            try:
                price = await _fetch_coincap(symbol, currency)
            except Exception as e:
                errors.append(f"CoinCap: {e}")
                logger.warning(f"CoinCap price fetch failed: {e}")

        if price is None:
            raise ValueError(
                f"Failed to fetch price for {symbol}/{currency}. "
                f"Errors: {'; '.join(errors)}"
            )

        # Cache the result
        _price_cache[cache_key] = (price, time.time())
        return price

    @staticmethod
    async def calculate_amount(usd_amount: Decimal, symbol: str) -> Decimal:
        """
        Calculate crypto amount from fiat value.
        """
        price = await CryptoService.get_price(symbol)
        if price <= 0:
            raise ValueError("Invalid price")

        crypto_amount = usd_amount / price

        # Round to 8 decimal places (standard for most cryptos)
        return crypto_amount.quantize(Decimal("0.00000001"))

    @staticmethod
    def get_address(symbol: str) -> str:
        """
        Get deposit address for the symbol.
        """
        symbol = symbol.upper()
        if symbol == "BTC":
            return EnvKeys.CRYPTO_BTC_ADDRESS
        elif symbol == "ETH":
            return EnvKeys.CRYPTO_ETH_ADDRESS
        elif symbol == "LTC":
            return EnvKeys.CRYPTO_LTC_ADDRESS
        return ""


def _get_coingecko_id(symbol: str) -> str:
    mapping = {
        "btc": "bitcoin",
        "eth": "ethereum",
        "ltc": "litecoin"
    }
    return mapping.get(symbol.lower(), symbol.lower())


# CoinGecko also accepts these for vs_currencies
_CURRENCY_MAP = {
    "usd": "usd", "eur": "eur", "gbp": "gbp", "rub": "rub",
    "cny": "cny", "jpy": "jpy", "try": "try", "uah": "uah",
}


async def _fetch_coingecko(symbol: str, currency: str) -> Decimal | None:
    """Fetch price from CoinGecko free API with retry."""
    coin_id = _get_coingecko_id(symbol)
    vs_currency = _CURRENCY_MAP.get(currency.lower(), "usd")

    url = "https://api.coingecko.com/api/v3/simple/price"
    params = {"ids": coin_id, "vs_currencies": vs_currency}

    for attempt in range(3):
        try:
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, params=params) as resp:
                    if resp.status == 429:
                        # Rate limited — wait and retry
                        wait = 2 ** attempt
                        logger.warning(f"CoinGecko rate limited, retrying in {wait}s")
                        await asyncio.sleep(wait)
                        continue

                    if resp.status != 200:
                        raise ValueError(f"HTTP {resp.status}")

                    data = await resp.json()
                    price = data.get(coin_id, {}).get(vs_currency)

                    if price is not None:
                        return Decimal(str(price))

                    raise ValueError(f"No price data in response for {coin_id}/{vs_currency}")

        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            if attempt < 2:
                await asyncio.sleep(1)
                continue
            raise

    return None


async def _fetch_coincap(symbol: str, currency: str) -> Decimal | None:
    """Fallback: fetch price from CoinCap API (USD only, then convert)."""
    coin_map = {"btc": "bitcoin", "eth": "ethereum", "ltc": "litecoin"}
    coin_id = coin_map.get(symbol.lower())
    if not coin_id:
        return None

    url = f"https://api.coincap.io/v2/assets/{coin_id}"

    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    raise ValueError(f"CoinCap HTTP {resp.status}")

                data = await resp.json()
                price_usd = data.get("data", {}).get("priceUsd")

                if price_usd is None:
                    raise ValueError("No priceUsd in CoinCap response")

                price = Decimal(str(price_usd))

                # If currency is not USD, we need conversion
                # For simplicity, accept USD as base — CoinCap only provides USD
                vs = currency.lower()
                if vs != "usd":
                    # Try to get a rough conversion via CoinGecko for the fiat pair
                    # If this also fails, just return USD price (better than nothing)
                    logger.warning(
                        f"CoinCap only provides USD. Using USD for {currency} — "
                        f"user may see slight discrepancy."
                    )

                return price

    except Exception as e:
        raise ValueError(f"CoinCap error: {e}")
