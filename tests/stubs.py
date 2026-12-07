"""Minimal stand-ins for Home Assistant, aiounifi, aiohttp and voluptuous.

They let the integration modules be imported, and a few classes be exercised,
without those packages installed. They do not behave like the real packages;
the real check is a run inside Home Assistant.
"""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import sys
import types

PREFIXES = ("homeassistant", "aiounifi", "aiohttp", "voluptuous")


class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Stub

    def __getitem__(cls, item):
        return cls


class Stub(metaclass=_Meta):
    """Accepts any construction, call or attribute."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__()

    def __init__(self, *args, **kwargs):
        pass

    def __call__(self, *args, **kwargs):
        return Stub()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Stub()

    def __getitem__(self, item):
        return Stub()

    def __setitem__(self, key, value):
        pass


def _identity(func=None, *args, **kwargs):
    return func


_SPECIAL = {"callback": _identity, "DeviceInfo": dict}


class _StubModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name in _SPECIAL:
            value = _SPECIAL[name]
        else:
            value = type(name, (Stub,), {})
        setattr(self, name, value)
        return value


class _Loader(importlib.abc.Loader):
    def create_module(self, spec):
        module = _StubModule(spec.name)
        module.__path__ = []
        return module

    def exec_module(self, module):
        pass


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in PREFIXES:
            return importlib.machinery.ModuleSpec(name, _Loader(), is_package=True)
        return None


def install() -> None:
    """Install the finder once."""
    if not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
