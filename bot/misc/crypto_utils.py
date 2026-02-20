import aiohttp
from decimal import Decimal
from bot.misc.env import EnvKeys

class CryptoService:
    @staticmethod
    async def get_price(symbol: str, currency: str = "usd") -> Decimal:
        """
        Fetch current crypto price from CoinGecko.
        """
        url = "https://api.coingecko.com/api/v3/simple/price"
        params = {
            "ids": _get_coingecko_id(symbol),
            "vs_currencies": currency
        }
        
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params) as response:
                if response.status != 200:
                    raise ValueError(f"Failed to fetch price for {symbol}")
                
                data = await response.json()
                price = data.get(_get_coingecko_id(symbol), {}).get(currency)
                
                if not price:
                    raise ValueError(f"Price not found for {symbol}")
                    
                return Decimal(str(price))

    @staticmethod
    async def calculate_amount(usd_amount: Decimal, symbol: str) -> Decimal:
        """
        Calculate crypto amount from USD value.
        """
        price = await CryptoService.get_price(symbol)
        if price <= 0:
            raise ValueError("Invalid price")
            
        # Add small buffer for volatility/network fees if needed
        # For now, simple conversion
        crypto_amount = usd_amount / price
        
        # Round to appropriate decimals (8 for BTC/LTC, 18 for ETH - actually displayed as 8 usually)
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
    symbol = symbol.lower()
    mapping = {
        "btc": "bitcoin",
        "eth": "ethereum",
        "ltc": "litecoin"
    }
    return mapping.get(symbol, symbol)
