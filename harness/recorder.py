from __future__ import annotations

from pathlib import Path
from typing import Any

import aiofiles
import orjson

from harness.models import RequestRecord


class JsonlRecorder:
    """Appends RequestRecord objects as JSONL lines. Async file writes."""

    def __init__(self, output_path: Path):
        self.output_path = output_path
        self._file: Any = None

    async def __aenter__(self) -> "JsonlRecorder":
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self._file = await aiofiles.open(self.output_path, mode="ab")
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._file:
            await self._file.close()
            self._file = None

    async def write(self, record: RequestRecord) -> None:
        if not self._file:
            raise RuntimeError("Recorder is not open. Use `async with JsonlRecorder(...)`.")
        line = orjson.dumps(record.model_dump(), option=orjson.OPT_APPEND_NEWLINE)
        await self._file.write(line)
