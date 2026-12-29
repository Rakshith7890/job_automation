"""One adapter per job source. Each turns that source's own format into `Job` records."""
from .adapters import ADAPTERS, fetch

__all__ = ["ADAPTERS", "fetch"]
