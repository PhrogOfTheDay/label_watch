from datetime import datetime, timezone

from pydantic import BaseModel, Field


class LabelMetadata(BaseModel):
    brand_name: list[str] = Field(default_factory=list)
    generic_name: list[str] = Field(default_factory=list)
    manufacturer_name: list[str] = Field(default_factory=list)

    set_id: str
    id: str
    version: str
    effective_time: str

    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def from_dict(cls, data: dict) -> "LabelMetadata":
        return cls(
            brand_name=data.get("openfda", {}).get("brand_name", []),
            generic_name=data.get("openfda", {}).get("generic_name", []),
            manufacturer_name=data.get("openfda", {}).get("manufacturer_name", []),
            set_id=data.get("set_id"),
            id=data.get("id"),
            version=data.get("version"),
            effective_time=data.get("effective_time"),
        )
