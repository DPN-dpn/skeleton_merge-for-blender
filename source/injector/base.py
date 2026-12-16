"""Abstract game adapter interface for extensible multi-game Skeleton Merge support."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, Type

from ..core.schema import MergeConfig


class GameAdapter(ABC):
    """Base interface for game-specific skeleton merge injection and removal."""

    game_id: str = ""

    @abstractmethod
    def inject(
        self,
        ini_path: str | Path,
        config: MergeConfig,
        create_backup: bool = True,
    ) -> str:
        """Inject skeleton merge shaders and INI logic into `ini_path`.

        Returns a human-readable summary message.
        """

    @abstractmethod
    def uninject(self, ini_path: str | Path) -> str:
        """Remove previously injected skeleton merge blocks from `ini_path`."""


_ADAPTERS: Dict[str, Type[GameAdapter]] = {}


def register_adapter(adapter_cls: Type[GameAdapter]) -> Type[GameAdapter]:
    _ADAPTERS[adapter_cls.game_id.upper()] = adapter_cls
    return adapter_cls


def get_adapter(game_id: str) -> GameAdapter:
    key = (game_id or "ZZMI").upper()
    cls = _ADAPTERS.get(key)
    if cls is None:
        raise ValueError(f"지원하지 않는 게임 어댑터입니다: {game_id}")
    return cls()
