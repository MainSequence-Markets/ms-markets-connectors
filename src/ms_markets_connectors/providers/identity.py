"""Names a provider owns in persisted metadata, error messages and account projections."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Venue:
    name: str
    title: str

    @property
    def account_id_field(self) -> str:
        return f"{self.name}_account_id"

    @property
    def asset_id_field(self) -> str:
        return f"{self.name}_asset_id"

    def asset_id(self, record: Any) -> Any:
        return getattr(record, self.asset_id_field)
