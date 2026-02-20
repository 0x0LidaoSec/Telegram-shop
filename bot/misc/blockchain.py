
import aiohttp
from decimal import Decimal
from bot.misc.env import EnvKeys
from bot.logger_mesh import logger

class BlockchainService:
    @staticmethod
    async def verify_transaction(symbol: str, tx_hash: str, expected_amount: Decimal) -> bool:
        """
        Verify if a transaction exists, has enough confirmations, and matches the amount/address.
        """
        symbol = symbol.upper()
        if symbol == "ETH":
            return await BlockchainService._verify_eth(tx_hash, expected_amount)
        elif symbol in ["BTC", "LTC"]:
            return await BlockchainService._verify_btc_ltc(symbol, tx_hash, expected_amount)
        return False

    @staticmethod
    async def _verify_eth(tx_hash: str, expected_amount: Decimal) -> bool:
        if not EnvKeys.ETHERSCAN_API_KEY:
            logger.error("ETHERSCAN_API_KEY missing")
            return False
            
        url = "https://api.etherscan.io/api"
        params = {
            "module": "proxy",
            "action": "eth_getTransactionByHash",
            "txhash": tx_hash,
            "apikey": EnvKeys.ETHERSCAN_API_KEY
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params) as resp:
                    data = await resp.json()
                    
                    if "result" not in data or not data["result"]:
                        return False
                        
                    tx = data["result"]
                    
                    # Check recipient
                    if tx.get("to", "").lower() != EnvKeys.CRYPTO_ETH_ADDRESS.lower():
                        return False
                        
                    # Check amount (Value is in Wei)
                    value_wei = Decimal(int(tx.get("value", "0"), 16))
                    value_eth = value_wei / Decimal("1000000000000000000")
                    
                    if value_eth < expected_amount:
                        return False

                    # Check confirmations (simplification: if blockNumber is present, it's mined)
                    # For stricter checks, would need eth_blockNumber to calc confirmations
                    return tx.get("blockNumber") is not None
                    
        except Exception as e:
            logger.error(f"ETH verification error: {e}")
            return False

    @staticmethod
    async def _verify_btc_ltc(symbol: str, tx_hash: str, expected_amount: Decimal) -> bool:
        # Using Blockcypher public API
        coin = "btc" if symbol == "BTC" else "ltc"
        url = f"https://api.blockcypher.com/v1/{coin}/main/txs/{tx_hash}"
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        return False
                        
                    data = await resp.json()
                    
                    # Check confirmations
                    min_conf = EnvKeys.BTC_MIN_CONFIRMATIONS if symbol == "BTC" else EnvKeys.LTC_MIN_CONFIRMATIONS
                    if data.get("confirmations", 0) < min_conf:
                        return False
                        
                    # Check outputs for our address
                    expected_address = EnvKeys.CRYPTO_BTC_ADDRESS if symbol == "BTC" else EnvKeys.CRYPTO_LTC_ADDRESS
                    
                    for output in data.get("outputs", []):
                        if expected_address in output.get("addresses", []):
                            # Value is in Satoshis
                            value = Decimal(output.get("value", 0)) / Decimal("100000000")
                            if value >= expected_amount:
                                return True
                                
                    return False
                    
        except Exception as e:
            logger.error(f"{symbol} verification error: {e}")
            return False
