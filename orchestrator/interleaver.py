from __future__ import annotations

from typing import Iterable


def alternating_platform_order(
    endpoints: dict[str, str],
    batch_index: int,
) -> list[tuple[str, str]]:
    """
    Alternate platform execution order by batch to reduce order bias.

    Batch 0: lambda -> ec2 (or insertion order)
    Batch 1: reversed
    Batch 2: normal
    ...
    """
    items = list(endpoints.items())
    if batch_index % 2 == 1:
        items.reverse()
    return items


def iter_batches(
    endpoints: dict[str, str], batch_ids: Iterable[str]
) -> list[list[tuple[str, str, str]]]:
    """Attach each batch id to an alternating platform order list."""
    result: list[list[tuple[str, str, str]]] = []
    for idx, batch_id in enumerate(batch_ids):
        result.append(
            [
                (platform, url, batch_id)
                for platform, url in alternating_platform_order(endpoints, idx)
            ]
        )
    return result
