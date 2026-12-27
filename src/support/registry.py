"""
Pluggable converter registry - compatibility shim re-exporting the original registry.
"""

from __future__ import annotations

from abc import ABC as ABC
from abc import abstractmethod as abstractmethod
from pathlib import Path as Path

# Re-export the original registry and its classes to maintain compatibility
from src.registry import DEFAULT_REGISTRY, Converter, Registry, UnsupportedFormatError, convert_file

__all__ = ["Converter", "Registry", "UnsupportedFormatError", "convert_file", "DEFAULT_REGISTRY"]
