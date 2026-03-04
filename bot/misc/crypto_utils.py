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
        Fetch current crypto price with caching and multiple fallback APIs.
        Priority: Binance → CryptoCompare → CoinCap
        """
        if currency is None:
            currency = EnvKeys.PAY_CURRENCY.lower()

        cache_key = f"{symbol}_{currency}"

        # Check cache first
        if cache_key in _price_cache:
            cached_price, cached_at = _price_cache[cache_key]
            if time.time() - cached_at < _CACHE_TTL:
                logger.debug(f"Price cache hit: {symbol}/{currency} = {cached_price}")
                return cached_price

        # Try APIs in order of reliability
        price = None
        errors = []

        # 1. Binance (most reliable, no auth, works from cloud)
        try:
            price = await _fetch_binance(symbol, currency)
            if price:
                logger.info(f"Binance price: {symbol}/{currency} = {price}")
        except Exception as e:
            errors.append(f"Binance: {e}")
            logger.warning(f"Binance price fetch failed: {e}")

        # 2. CryptoCompare fallback
        if price is None:
            try:
                price = await _fetch_cryptocompare(symbol, currency)
                if price:
                    logger.info(f"CryptoCompare price: {symbol}/{currency} = {price}")
            except Exception as e:
                errors.append(f"CryptoCompare: {e}")
                logger.warning(f"CryptoCompare price fetch failed: {e}")

        # 3. CoinCap fallback (USD only)
        if price is None:
            try:
                price = await _fetch_coincap(symbol, currency)
                if price:
                    logger.info(f"CoinCap price: {symbol}/{currency} = {price}")
            except Exception as e:
                errors.append(f"CoinCap: {e}")
                logger.warning(f"CoinCap price fetch failed: {e}")

        if price is None or price <= 0:
            raise ValueError(
                f"All price APIs failed for {symbol}/{currency}. "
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


# ─── Binance Public API (no auth required) ───────────────────────────

# Binance uses trading pair symbols like BTCUSDT
_BINANCE_PAIRS = {
    ("btc", "usd"): "BTCUSDT",
    ("btc", "usdt"): "BTCUSDT",
    ("btc", "eur"): "BTCEUR",
    ("eth", "usd"): "ETHUSDT",
    ("eth", "usdt"): "ETHUSDT",
    ("eth", "eur"): "ETHEUR",
    ("ltc", "usd"): "LTCUSDT",
    ("ltc", "usdt"): "LTCUSDT",
    ("ltc", "eur"): "LTCEUR",
}


async def _fetch_binance(symbol: str, currency: str) -> Decimal | None:
    """Fetch price from Binance public ticker API. No auth needed."""
    pair = _BINANCE_PAIRS.get((symbol.lower(), currency.lower()))
    if not pair:
        # Try USDT pair as fallback
        pair = _BINANCE_PAIRS.get((symbol.lower(), "usd"))
        if not pair:
            raise ValueError(f"No Binance pair for {symbol}/{currency}")

    url = f"https://api.binance.com/api/v3/ticker/price?symbol={pair}"
    timeout = aiohttp.ClientTimeout(total=10)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise ValueError(f"Binance HTTP {resp.status}: {text[:100]}")

            data = await resp.json()
            price_str = data.get("price")
            if price_str:
                return Decimal(price_str)

            raise ValueError("No price in Binance response")


# ─── CryptoCompare API (free, generous limits) ───────────────────────

async def _fetch_cryptocompare(symbol: str, currency: str) -> Decimal | None:
    """Fetch price from CryptoCompare."""
    sym = symbol.upper()
    cur = currency.upper()

    url = f"https://min-api.cryptocompare.com/data/price?fsym={sym}&tsyms={cur}"
    timeout = aiohttp.ClientTimeout(total=10)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                raise ValueError(f"CryptoCompare HTTP {resp.status}")

            data = await resp.json()
            price = data.get(cur)
            if price is not None:
                return Decimal(str(price))

            raise ValueError(f"No {cur} price in CryptoCompare response: {data}")


# ─── CoinCap API (USD only, no auth) ─────────────────────────────────

_COINCAP_IDS = {"btc": "bitcoin", "eth": "ethereum", "ltc": "litecoin"}


async def _fetch_coincap(symbol: str, currency: str) -> Decimal | None:
    """Fallback: fetch USD price from CoinCap."""
    coin_id = _COINCAP_IDS.get(symbol.lower())
    if not coin_id:
        return None

    url = f"https://api.coincap.io/v2/assets/{coin_id}"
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

            if currency.lower() != "usd":
                logger.warning(
                    f"CoinCap only provides USD prices. "
                    f"Using USD price for {currency} — may differ slightly."
                )

            return price
