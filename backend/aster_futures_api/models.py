from pydantic import BaseModel, ConfigDict, alias_generators


class AsterModel(BaseModel):
    model_config = ConfigDict(alias_generator=alias_generators.to_camel, validate_by_name=True, extra="ignore")
