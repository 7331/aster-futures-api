from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, TypeAdapter, model_validator
from pydantic.alias_generators import to_camel

type PositiveAmount = Annotated[Decimal, Field(gt=0)]
type NonNegativeAmount = Annotated[Decimal, Field(ge=0)]
type TimestampMilliseconds = Annotated[StrictInt, Field(gt=0)]
type Symbol = Annotated[str, Field(pattern=r"^[\w-]*[^\W_][\w-]*$")]


SYMBOL = TypeAdapter(Symbol)


def normalize_symbol(symbol: str) -> str:
    return SYMBOL.validate_python(symbol.strip().upper())


class AsterResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )


class AsterBody(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )

    def to_parameters(self) -> dict[str, str]:
        return {
            key: format(value, "f") if isinstance(value, Decimal) else str(value)
            for key, value in self.model_dump(by_alias=True, exclude_none=True).items()
        }


class Kline(AsterResponse):
    open_time_milliseconds: TimestampMilliseconds = Field(alias="t")
    close_time_milliseconds: TimestampMilliseconds = Field(alias="T")
    open: PositiveAmount = Field(alias="o")
    high: PositiveAmount = Field(alias="h")
    low: PositiveAmount = Field(alias="l")
    close: PositiveAmount = Field(alias="c")
    volume: NonNegativeAmount = Field(alias="v")
    quote_volume: NonNegativeAmount = Field(alias="q")
    trade_count: StrictInt = Field(alias="n", ge=0)
    taker_buy_volume: NonNegativeAmount = Field(alias="V")
    taker_buy_quote_volume: NonNegativeAmount = Field(alias="Q")

    @model_validator(mode="after")
    def validate_bar(self) -> Self:
        if self.close_time_milliseconds < self.open_time_milliseconds:
            raise ValueError("Kline closes before it opens")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Kline prices fall outside the high and low")
        return self
