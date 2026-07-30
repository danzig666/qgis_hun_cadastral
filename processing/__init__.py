"""Processing-integráció a Kataszteri vetületfelismerőhöz."""

from __future__ import annotations

__all__ = ["HccdProvider", "PROVIDER_ID"]


def __getattr__(name):  # pragma: no cover - késleltetett import
    if name in __all__:
        from .provider import PROVIDER_ID, HccdProvider

        return {"HccdProvider": HccdProvider, "PROVIDER_ID": PROVIDER_ID}[name]
    raise AttributeError(name)
