"""geosint: photo geolocation and verification with evidence."""

__version__ = "0.1.0"
__released__ = "2026-12-21"

__all__ = ["Geosint", "__version__"]


def __getattr__(name: str):
    if name == "Geosint":
        from geosint.sdk import Geosint

        return Geosint
    raise AttributeError(name)
