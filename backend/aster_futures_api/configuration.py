from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, WebsocketUrl, field_validator, model_validator

type AsterWalletAddress = Annotated[str, Field(pattern=r"^0x[0-9a-fA-F]{40}$")]


class AsterCredentials(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, extra="forbid")

    user_address: AsterWalletAddress
    agent_address: AsterWalletAddress | None = None
    private_key: SecretStr = Field(repr=False, exclude=True)


class AsterAPIConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, allow_inf_nan=False, extra="forbid")

    base_url: str = "https://fapi.asterdex.com"
    timeout_seconds: float = Field(default=15, gt=0)
    credentials: AsterCredentials | None = None

    @model_validator(mode="after")
    def validate_origin(self) -> Self:
        url = HttpUrl(self.base_url)
        if url.username or url.password or url.path != "/" or url.query or url.fragment or not url.port:
            raise ValueError("Expected an HTTP origin without credentials or a path")
        if self.credentials and url.scheme != "https":
            raise ValueError("Signed requests require HTTPS")
        return self


class AsterStreamConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, extra="forbid")

    stream_url: str = "wss://fstream.asterdex.com/stream?streams="
    ping_interval_seconds: int = Field(default=15, gt=0)
    open_timeout_seconds: int = Field(default=30, gt=0)
    mark_timeout_seconds: int = Field(default=5, gt=0)
    book_timeout_seconds: int = Field(default=15, gt=0)
    kline_timeout_seconds: int = Field(default=120, gt=0)
    reconnect_seconds: int = Field(default=3, gt=0)
    maximum_reconnect_seconds: int = Field(default=30, gt=0)
    warning_interval_seconds: int = Field(default=600, gt=0)

    @field_validator("stream_url")
    @classmethod
    def validate_stream_url(cls, value: str) -> str:
        url = WebsocketUrl(value)
        if url.username or url.password or not url.port or url.fragment or url.query != "streams=":
            raise ValueError("Expected a WebSocket URL ending in ?streams= without credentials")
        return str(url)
