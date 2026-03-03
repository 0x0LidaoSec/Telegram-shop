
import aiohttp
import asyncio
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
            logger.error("ETHERSCAN_API_KEY missing — cannot verify ETH transactions")
            return False

        timeout = aiohttp.ClientTimeout(total=15)
        base_url = "https://api.etherscan.io/api"

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                # 1. Get transaction details
                tx_params = {
                    "module": "proxy",
                    "action": "eth_getTransactionByHash",
                    "txhash": tx_hash,
                    "apikey": EnvKeys.ETHERSCAN_API_KEY
                }

                async with session.get(base_url, params=tx_params) as resp:
                    data = await resp.json()

                    if "result" not in data or not data["result"]:
                        logger.warning(f"ETH TX not found: {tx_hash}")
                        return False

                    tx = data["result"]

                    # Check recipient address
                    to_addr = (tx.get("to") or "").lower()
                    expected_addr = EnvKeys.CRYPTO_ETH_ADDRESS.lower()
                    if to_addr != expected_addr:
                        logger.warning(
                            f"ETH TX {tx_hash}: recipient mismatch "
                            f"(got {to_addr}, expected {expected_addr})"
                        )
                        return False

                    # Check amount (value is in Wei, hex)
                    value_hex = tx.get("value", "0x0")
                    value_wei = Decimal(int(value_hex, 16))
                    value_eth = value_wei / Decimal("1000000000000000000")

                    if value_eth < expected_amount:
                        logger.warning(
                            f"ETH TX {tx_hash}: amount too low "
                            f"(got {value_eth}, expected {expected_amount})"
                        )
                        return False

                    # Check if mined
                    tx_block = tx.get("blockNumber")
                    if tx_block is None:
                        logger.info(f"ETH TX {tx_hash}: not yet mined (pending)")
                        return False

                # 2. Get current block number for confirmation count
                block_params = {
                    "module": "proxy",
                    "action": "eth_blockNumber",
                    "apikey": EnvKeys.ETHERSCAN_API_KEY
                }

                async with session.get(base_url, params=block_params) as resp:
                    block_data = await resp.json()
                    current_block_hex = block_data.get("result", "0x0")

                    try:
                        current_block = int(current_block_hex, 16)
                        tx_block_num = int(tx_block, 16)
                        confirmations = current_block - tx_block_num

                        min_conf = EnvKeys.ETH_MIN_CONFIRMATIONS
                        if confirmations < min_conf:
                            logger.info(
                                f"ETH TX {tx_hash}: {confirmations}/{min_conf} confirmations"
                            )
                            return False

                        logger.info(
                            f"ETH TX {tx_hash}: verified with {confirmations} confirmations"
                        )
                        return True

                    except (ValueError, TypeError) as e:
                        logger.error(f"ETH block number parse error: {e}")
                        # Fallback: if block exists, consider it mined
                        return tx_block is not None

        except asyncio.TimeoutError:
            logger.error(f"ETH verification timeout for TX: {tx_hash}")
            return False
        except Exception as e:
            logger.error(f"ETH verification error: {e}")
            return False

    @staticmethod
    async def _verify_btc_ltc(symbol: str, tx_hash: str, expected_amount: Decimal) -> bool:
        # Using Blockcypher public API
        coin = "btc" if symbol == "BTC" else "ltc"
        url = f"https://api.blockcypher.com/v1/{coin}/main/txs/{tx_hash}"

        timeout = aiohttp.ClientTimeout(total=15)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url) as resp:
                    if resp.status == 429:
                        logger.warning(f"{symbol} Blockcypher rate limited for TX: {tx_hash}")
                        return False

                    if resp.status != 200:
                        logger.warning(f"{symbol} TX lookup failed: HTTP {resp.status}")
                        return False

                    data = await resp.json()

                    # Check confirmations
                    min_conf = (
                        EnvKeys.BTC_MIN_CONFIRMATIONS if symbol == "BTC"
                        else EnvKeys.LTC_MIN_CONFIRMATIONS
                    )
                    confirmations = data.get("confirmations", 0)

                    if confirmations < min_conf:
                        logger.info(
                            f"{symbol} TX {tx_hash}: "
                            f"{confirmations}/{min_conf} confirmations"
                        )
                        return False

                    # Check outputs for our address
                    expected_address = (
                        EnvKeys.CRYPTO_BTC_ADDRESS if symbol == "BTC"
                        else EnvKeys.CRYPTO_LTC_ADDRESS
                    )

                    for output in data.get("outputs", []):
                        addresses = output.get("addresses", [])
                        if expected_address in addresses:
                            # Value is in Satoshis
                            value = Decimal(output.get("value", 0)) / Decimal("100000000")
                            if value >= expected_amount:
                                logger.info(
                                    f"{symbol} TX {tx_hash}: verified "
                                    f"({value} {symbol}, {confirmations} conf)"
                                )
                                return True

                    logger.warning(
                        f"{symbol} TX {tx_hash}: address {expected_address} "
                        f"not found in outputs or amount too low"
                    )
                    return False

        except asyncio.TimeoutError:
            logger.error(f"{symbol} verification timeout for TX: {tx_hash}")
            return False
        except Exception as e:
            logger.error(f"{symbol} verification error: {e}")
            return False
