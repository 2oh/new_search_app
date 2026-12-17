"""Bounded, local timing records for slow composite row expansion."""

from datetime import datetime
import json
import os
from pathlib import Path
from threading import Lock


SLOW_EXPANSION_SECONDS = 0.250
MAX_LOG_BYTES = 256 * 1024
_log_lock = Lock()


def record_slow_expansion(*, expanded, stock_view, preview, parts, occurrences, pdfs,
                          wait_seconds, work_seconds, total_seconds, outcome):
    if total_seconds < SLOW_EXPANSION_SECONDS:
        return
    try:
        local = Path(os.environ.get('LOCALAPPDATA') or Path.home())
        path = local / 'DrawingPdfSearch' / 'assy-expansion.log'
        record = dict(
            time=datetime.now().astimezone().isoformat(timespec='seconds'),
            operation='expand' if expanded else 'collapse',
            view='stock' if stock_view else 'results',
            preview=preview,
            parts=parts,
            assy_occurrences=occurrences,
            pdf_candidates=pdfs,
            wait_ms=round(wait_seconds * 1000, 1),
            work_ms=round(work_seconds * 1000, 1),
            total_ms=round(total_seconds * 1000, 1),
            outcome=outcome,
        )
        line = (json.dumps(record) + '\n').encode('utf-8')
        with _log_lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size + len(line) > MAX_LOG_BYTES:
                path.replace(path.with_suffix('.log.1'))
            with path.open('ab') as output:
                output.write(line)
    except OSError:
        # Logging is optional even if the local folder is unavailable.
        return
