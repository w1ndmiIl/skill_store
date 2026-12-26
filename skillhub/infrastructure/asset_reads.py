"""Bounded, ordered I/O for large collections of small local assets."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import chain, islice


_MAX_BATCHES = 16
# Threads start lazily. Library and project scans share this one limit.
_READERS = ThreadPoolExecutor(max_workers=_MAX_BATCHES, thread_name_prefix="skill-assets")


def ordered_asset_batches(items, read_batch, *, batch_size=32, min_items=128):
    """Yield read_batch(list) results in input order with at most 16 batches in flight."""
    source = iter(items)
    first = list(islice(source, min_items))
    if len(first) < min_items:
        for start in range(0, len(first), batch_size):
            yield read_batch(first[start:start + batch_size])
        return

    source = chain(first, source)
    pending = deque()
    try:
        while batch := list(islice(source, batch_size)):
            pending.append(_READERS.submit(read_batch, batch))
            if len(pending) >= _MAX_BATCHES:
                yield pending.popleft().result()
        while pending:
            yield pending.popleft().result()
    finally:
        # On an error or early close, stop queued work and let started reads
        # release their handles before the caller replaces or removes files.
        for future in pending:
            future.cancel()
        for future in pending:
            if not future.cancelled():
                future.exception()
