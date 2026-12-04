"""Optional dump of outgoing chat request bodies, for finding what breaks prompt caching.

Set LLM_REQUEST_DUMP_DIR to a folder to turn it on; it is off by default. Bodies go to
<dir>/<chat id>/<time>.json, one file per request to an OpenAI-compatible connection.
Background tasks (titles, tags, follow-ups) are skipped so a chat's files are its own
turns. Compare them with `python scripts/cache_probe.py diff <dir>`. The files hold the
conversation in full and no headers; delete them when done.
"""

import logging
import os
import re
import time
from pathlib import Path

log = logging.getLogger(__name__)

DUMP_DIR = os.environ.get('LLM_REQUEST_DUMP_DIR', '').strip()


def dump_llm_request(body: str | bytes, metadata: dict | None) -> None:
    if not DUMP_DIR or (metadata or {}).get('task'):
        return
    try:
        chat_id = re.sub(r'[^A-Za-z0-9_-]', '_', str((metadata or {}).get('chat_id') or 'no-chat'))[:64]
        folder = Path(DUMP_DIR) / chat_id
        folder.mkdir(parents=True, exist_ok=True)
        text = body if isinstance(body, str) else body.decode('utf-8', 'replace')
        (folder / f'{time.time_ns()}.json').write_text(text, encoding='utf-8')
    except Exception:
        log.exception('Could not dump the chat request body')
