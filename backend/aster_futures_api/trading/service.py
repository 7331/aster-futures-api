from collections import OrderedDict
from collections.abc import Sequence
from decimal import Decimal
from functools import partial

from aster_futures_api.configuration import BRACKET_LIFETIME_SECONDS, COMMISSION_CACHE_SIZE, COMMISSION_LIFETIME_SECONDS
from aster_futures_api.infrastructure.aster_api.account_client import AccountClient
from aster_futures_api.infrastructure.aster_api.schemas import (
    AssetBalance,
    AsterInputError,
    AsterResponseError,
    CommissionRate,
    MarginType,
    Position,
    PositionSide,
    SymbolLeverageBrackets,
    UserTrade,
    normalize_symbol,
)
from aster_futures_api.infrastructure.aster_api.snapshot import Snapshot


class AccountService:
    def __init__(self, *, client: AccountClient) -> None:
        self.client = client
        self.brackets = Snapshot(load=client.read_leverage_brackets, lifetime_seconds=BRACKET_LIFETIME_SECONDS)
        self.commissions: OrderedDict[str, Snapshot[CommissionRate]] = OrderedDict()

    def close(self) -> None:
        self.brackets.close()
        for snapshot in self.commissions.values():
            snapshot.close()
        self.commissions.clear()

    async def list_balances(self) -> list[AssetBalance]:
        return await self.client.list_balances()

    async def list_positions(self, *, symbol: str | None = None) -> list[Position]:
        positions = await self.client.list_positions(symbol=symbol)
        if not positions:
            raise AsterResponseError("Aster returned no position information")
        return positions

    async def list_trades(
        self, symbol: str, *, limit: int, start_time_milliseconds: int | None = None
    ) -> list[UserTrade]:
        if limit <= 0 or (start_time_milliseconds is not None and start_time_milliseconds < 0):
            raise AsterInputError("Expected a positive trade limit and a nonnegative start time")
        return await self.client.list_trades(symbol, limit=limit, start_time_milliseconds=start_time_milliseconds)

    async def get_held_quantity(self, symbol: str, *, position_side: PositionSide) -> Decimal:
        positions = await self.list_positions(symbol=symbol)
        return self.measure_held_quantity(positions, symbol=symbol, position_side=position_side)

    @staticmethod
    def measure_held_quantity(positions: Sequence[Position], *, symbol: str, position_side: PositionSide) -> Decimal:
        symbol = normalize_symbol(symbol)
        matching = [row for row in positions if row.symbol == symbol and row.position_side is position_side]
        if len(matching) != 1:
            raise AsterResponseError("Expected one position for the requested symbol and side")
        return abs(matching[0].position_amount)

    async def get_commission_rate(self, symbol: str) -> CommissionRate:
        symbol = normalize_symbol(symbol)
        if symbol in self.commissions:
            self.commissions.move_to_end(symbol)
        else:
            if len(self.commissions) >= COMMISSION_CACHE_SIZE:
                self.commissions.popitem(last=False)
            self.commissions[symbol] = Snapshot(
                load=partial(self.client.get_commission_rate, symbol), lifetime_seconds=COMMISSION_LIFETIME_SECONDS
            )
        return await self.commissions[symbol].get_value()

    async def get_leverage_brackets(self) -> tuple[SymbolLeverageBrackets, ...]:
        return await self.brackets.get_value()

    async def prepare_isolated_leverage(
        self, symbol: str, *, leverage: int, position_side: PositionSide
    ) -> list[Position]:
        symbol = normalize_symbol(symbol)
        if leverage <= 0:
            raise AsterInputError("Expected positive leverage")
        await self.client.set_margin_type(symbol, margin_type=MarginType.ISOLATED)
        await self.client.set_leverage(symbol, leverage=leverage)
        positions = await self.list_positions(symbol=symbol)
        self.measure_held_quantity(positions, symbol=symbol, position_side=position_side)
        if any(row.margin_type is not MarginType.ISOLATED or row.leverage != leverage for row in positions):
            raise AsterResponseError("The position does not confirm the requested isolated leverage")
        return positions
