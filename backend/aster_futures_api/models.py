from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, alias_generators, model_validator

type Symbol = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[\w-]*[^\W_][\w-]*$")]


class AsterModel(BaseModel):
    model_config = ConfigDict(alias_generator=alias_generators.to_camel, validate_by_name=True, extra="allow")


class SymbolQuery(AsterModel, extra="forbid", strict=True):
    symbol: Symbol


class OptionalSymbolQuery(AsterModel, extra="forbid"):
    symbol: Symbol | None = None


class Kline(AsterModel, frozen=True):
    open_time_milliseconds: StrictInt = Field(validation_alias="t", gt=0)
    open: Decimal = Field(validation_alias="o", gt=0)
    high: Decimal = Field(validation_alias="h", gt=0)
    low: Decimal = Field(validation_alias="l", gt=0)
    close: Decimal = Field(validation_alias="c", gt=0)
    volume: Decimal = Field(validation_alias="v", ge=0)
    close_time_milliseconds: StrictInt = Field(validation_alias="T", gt=0)
    quote_volume: Decimal = Field(validation_alias="q", ge=0)
    trade_count: StrictInt = Field(validation_alias="n", ge=0)
    taker_buy_volume: Decimal = Field(validation_alias="V", ge=0)
    taker_buy_quote_volume: Decimal = Field(validation_alias="Q", ge=0)

    @model_validator(mode="before")
    @classmethod
    def read_candle(cls, value: object) -> object:
        match value:
            case [*fields, str()]:
                return dict(zip(cls.model_fields, fields, strict=True))
            case _:
                return value

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.close_time_milliseconds < self.open_time_milliseconds:
            raise ValueError("The candle closes before it opens")
        if not (self.low <= self.open <= self.high and self.low <= self.close <= self.high):
            raise ValueError("The candle open and close must be within its low and high")
        return self
