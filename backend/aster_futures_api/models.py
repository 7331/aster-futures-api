from decimal import Decimal
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    TypeAdapter,
    ValidationInfo,
    model_validator,
)
from pydantic.alias_generators import to_camel

type AsterPositiveAmount = Annotated[Decimal, Field(gt=0)]
type AsterNonNegativeAmount = Annotated[Decimal, Field(ge=0)]
type AsterTimestampMilliseconds = Annotated[StrictInt, Field(gt=0)]
type AsterSymbol = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[\w-]*[^\W_][\w-]*$")
]


def normalize_symbol(symbol: str) -> str:
    return TypeAdapter(AsterSymbol).validate_python(symbol)


class AsterQuery(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True, frozen=True, extra="forbid")

    def to_params(self) -> dict[str, str | int]:
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)

    def __structlog__(self) -> dict[str, str | int]:
        return self.to_params()


class AsterSymbolQuery(AsterQuery):
    symbol: AsterSymbol


class AsterBody(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )

    def to_data(self) -> dict[str, str | int]:
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)

    def __structlog__(self) -> dict[str, str | int]:
        return self.to_data()


class AsterResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        extra="allow",
        frozen=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )

    @model_validator(mode="before")
    @classmethod
    def validate_exchange_code(cls, value: object) -> object:
        match value:
            case {"code": code} if code not in (200, "200"):
                raise ValueError("Aster returned an error in the response body")
            case _:
                return value


class AsterSymbolResponse(AsterResponse):
    symbol: AsterSymbol

    @model_validator(mode="after")
    def validate_symbol(self, info: ValidationInfo) -> Self:
        if info.context is not None and self.symbol != info.context.symbol:
            raise ValueError("The response belongs to another symbol")
        return self


class AsterKline(AsterResponse):
    open_time_milliseconds: AsterTimestampMilliseconds = Field(alias="t")
    close_time_milliseconds: AsterTimestampMilliseconds = Field(alias="T")
    open: AsterPositiveAmount = Field(alias="o")
    high: AsterPositiveAmount = Field(alias="h")
    low: AsterPositiveAmount = Field(alias="l")
    close: AsterPositiveAmount = Field(alias="c")
    volume: AsterNonNegativeAmount = Field(alias="v")
    quote_volume: AsterNonNegativeAmount = Field(alias="q")
    trade_count: StrictInt = Field(alias="n", ge=0)
    taker_buy_volume: AsterNonNegativeAmount = Field(alias="V")
    taker_buy_quote_volume: AsterNonNegativeAmount = Field(alias="Q")

    @model_validator(mode="after")
    def validate_bar(self) -> Self:
        if self.close_time_milliseconds < self.open_time_milliseconds:
            raise ValueError("Kline closes before it opens")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Kline prices fall outside the high and low")
        return self
