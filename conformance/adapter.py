"""Select one installed adapter per process. No imports from a provider's test tree."""

from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import distribution
from types import ModuleType


@dataclass(frozen=True)
class Adapter:
    name: str
    feed: str
    adjustment: str
    calendar: str

    @property
    def package(self) -> str:
        return self.name + "_connectors"

    @property
    def prefix(self) -> str:
        return self.name.upper()

    @property
    def title(self) -> str:
        return self.name.title()

    def module(self, path: str) -> ModuleType:
        return import_module(f"{self.package}.{path}")

    def symbol(self, path: str, template: str):
        name = template.format(name=self.name, prefix=self.prefix, title=self.title)
        return getattr(self.module(path), name)


def installed_adapter() -> Adapter:
    from importlib.metadata import PackageNotFoundError

    choices = []
    for adapter in (
        Adapter("alpaca", "sip", "all", "NYSE"),
        Adapter("binance", "spot", "raw", "CRYPTO_24_7"),
    ):
        try:
            distribution(adapter.package)
        except PackageNotFoundError:
            continue
        choices.append(adapter)
    if len(choices) != 1:
        raise RuntimeError("Run conformance in an isolated environment with one provider wheel.")
    return choices[0]


provider = installed_adapter()
