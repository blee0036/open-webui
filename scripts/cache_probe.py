#!/usr/bin/env python3
"""Prompt-cache checks for Claude behind an OpenAI-compatible gateway such as new-api.

probe  Sends one short conversation in each request format straight to the gateway:
       three requests, each the previous one plus a turn, with a ~5K-token system
       prompt. Requests 2 and 3 should read what request 1 wrote. A few cents on Sonnet.

           set NEWAPI_BASE_URL=https://your-new-api/v1
           set NEWAPI_API_KEY=sk-...
           python scripts/cache_probe.py probe --model claude-sonnet-5-5

       --stream, --tools and --effort make the requests look like Open WebUI's; --size 250
       tries a long prompt (costs about a dollar a request on Sonnet when it misses);
       --turns 8 makes a longer conversation; --verbose prints each reply and raw usage.
       "usage-shape" tells apart upstreams that report usage differently (A: OpenAI
       Responses fields, B: Claude-style cache fields), which shows when a gateway spreads
       one conversation over several backends, each with its own cache.

diff   Compares the request bodies Open WebUI wrote with LLM_REQUEST_DUMP_DIR set, chat by
       chat, and names the first place where a request is not the previous one plus new
       turns. That place is what breaks the cache.

           python scripts/cache_probe.py diff D:/tmp/llm-dumps

Standard library only. The key is read from the environment and never printed.
"""

import argparse
import difflib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FORMATS = ('responses', 'chat', 'chat-cc', 'messages')
# (question, item looked up by the tool, answer)
TURNS = [
    ('What is the code for item 12?', 12, 'The code for item 12 is 04965.'),
    ('And the code for item 250?', 250, 'The code for item 250 is 08371.'),
    ('Which shelf holds item 99?', 99, 'Item 99 is on shelf 25.'),
]
# More turns for --turns, in the same shape.
TURNS += [
    (f'And the code for item {n}?', n, f'The code for item {n} is {(n * 7919) % 10007:05d}.')
    for n in (31, 47, 88, 120, 161, 203, 244, 277, 290)
]
CACHE = {'type': 'ephemeral'}
TOOL = {
    'name': 'lookup_item',
    'description': 'Look up one item in the reference table by its number.',
    'parameters': {'type': 'object', 'properties': {'item': {'type': 'integer'}}, 'required': ['item']},
}


def system_prompt(run_id: str, size: int | None = None) -> str:
    """About `size` thousand tokens of reference table; 300 rows (~5.5K tokens) by default."""
    # The run id comes first so every run starts cold instead of reading an earlier run.
    lines = [f'Test run {run_id}. You are a test assistant. Answer in one short sentence.']
    for i in range(1, (size * 1000 // 18 if size else 300) + 1):
        lines.append(
            f'Reference {i:03d}: the code for item {i} is {(i * 7919) % 10007:05d}, '
            f'kept on shelf {i % 37}, row {i % 11}, checked by team {chr(65 + i % 26)}.'
        )
    return '\n'.join(lines)


def history(rounds: int, tools: bool) -> list[tuple]:
    """The conversation before the newest question, as format-free events, then that question."""
    events = []
    for index, (question, item, answer) in enumerate(TURNS[:rounds]):
        events.append(('user', question))
        if index == rounds - 1:
            break
        if tools:
            call_id = f'toolu_probe{index:02d}'
            events.append(('call', call_id, json.dumps({'item': item})))
            result = {'item': item, 'code': f'{(item * 7919) % 10007:05d}', 'shelf': item % 37}
            events.append(('result', call_id, json.dumps(result)))
        events.append(('assistant', answer))
    return events


def build(fmt: str, model: str, system: str, rounds: int, args) -> tuple[str, dict]:
    """Path and body for a request holding the first `rounds` questions, earlier answers included."""
    events = history(rounds, args.tools)
    limit = 2000 if args.effort else 300

    if fmt == 'responses':
        # The shape Open WebUI sends (routers/openai.py convert_to_responses_payload).
        items = [{'type': 'message', 'role': 'developer', 'content': [{'type': 'input_text', 'text': system}]}]
        for event in events:
            if event[0] == 'call':
                items.append({'type': 'function_call', 'call_id': event[1], 'name': TOOL['name'], 'arguments': event[2]})
            elif event[0] == 'result':
                items.append({'type': 'function_call_output', 'call_id': event[1], 'output': event[2]})
            else:
                kind = 'output_text' if event[0] == 'assistant' else 'input_text'
                items.append({'type': 'message', 'role': event[0], 'content': [{'type': kind, 'text': event[1]}]})
        body = {'model': model, 'input': items, 'max_output_tokens': limit}
        if args.tools:
            body['tools'] = [{'type': 'function', **TOOL}]
        if args.effort:
            body['reasoning'] = {'effort': args.effort}
        if args.stream:
            body['stream'] = True
        return '/responses', body

    if fmt in ('chat', 'chat-cc'):
        marked = fmt == 'chat-cc'  # cache_control on content parts, which some gateways pass on
        messages = [
            {'role': 'system', 'content': [{'type': 'text', 'text': system, 'cache_control': CACHE}] if marked else system}
        ]
        for index, event in enumerate(events):
            last = index == len(events) - 1
            if event[0] == 'call':
                call = {'id': event[1], 'type': 'function', 'function': {'name': TOOL['name'], 'arguments': event[2]}}
                messages.append({'role': 'assistant', 'content': None, 'tool_calls': [call]})
                continue
            text = event[2] if event[0] == 'result' else event[1]
            content = [{'type': 'text', 'text': text, 'cache_control': CACHE}] if marked and last else text
            if event[0] == 'result':
                messages.append({'role': 'tool', 'tool_call_id': event[1], 'content': content})
            else:
                messages.append({'role': event[0], 'content': content})
        body = {'model': model, 'messages': messages, 'max_tokens': limit}
        if args.tools:
            body['tools'] = [{'type': 'function', 'function': TOOL}]
        if args.effort:
            body['reasoning_effort'] = args.effort
        if args.stream:
            body['stream'] = True
            body['stream_options'] = {'include_usage': True}
        return '/chat/completions', body

    # Claude's own format, marked on the system prompt and on the newest turn.
    messages = []
    for index, event in enumerate(events):
        if event[0] == 'call':
            role, block = 'assistant', {'type': 'tool_use', 'id': event[1], 'name': TOOL['name'], 'input': json.loads(event[2])}
        elif event[0] == 'result':
            role, block = 'user', {'type': 'tool_result', 'tool_use_id': event[1], 'content': event[2]}
        else:
            role, block = event[0], {'type': 'text', 'text': event[1]}
        if index == len(events) - 1:
            block['cache_control'] = CACHE
        messages.append({'role': role, 'content': [block]})
    body = {
        'model': model,
        'max_tokens': limit,
        'system': [{'type': 'text', 'text': system, 'cache_control': CACHE}],
        'messages': messages,
    }
    if args.tools:
        body['tools'] = [{'name': TOOL['name'], 'description': TOOL['description'], 'input_schema': TOOL['parameters']}]
    if args.effort:
        body['thinking'] = {'type': 'adaptive'}
        body['output_config'] = {'effort': args.effort}
    if args.stream:
        body['stream'] = True
    return '/messages', body


def post(base_url: str, key: str, path: str, body: dict) -> dict:
    """(usage, reply text, how the reply ended), read from the events when the body streams."""
    request = urllib.request.Request(
        base_url.rstrip('/') + path,
        data=json.dumps(body).encode(),
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {key}',
            'x-api-key': key,
            'anthropic-version': '2023-06-01',
        },
        method='POST',
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        if not body.get('stream'):
            data = json.loads(response.read())
            return data.get('usage') or {}, reply_text(data), reply_status(data)
        usage, text, status = {}, [], None
        for raw in response:
            line = raw.decode('utf-8', 'replace').strip()
            if not line.startswith('data:') or line[5:].strip() in ('', '[DONE]'):
                continue
            try:
                event = json.loads(line[5:])
            except ValueError:
                continue
            if event.get('type') == 'error' or (event.get('error') and not event.get('choices')):
                raise RuntimeError(f'stream error: {json.dumps(event)[:300]}')
            # chat chunks and message_delta carry `usage`; response.completed and message_start nest it.
            for found in (event.get('usage'), (event.get('response') or {}).get('usage'), (event.get('message') or {}).get('usage')):
                if isinstance(found, dict):
                    usage.update({k: v for k, v in found.items() if v is not None})
            delta = event.get('delta')
            if event.get('type') == 'response.output_text.delta' and isinstance(delta, str):
                text.append(delta)
            elif isinstance(delta, dict) and isinstance(delta.get('text'), str):  # Claude content_block_delta
                text.append(delta['text'])
            for choice in event.get('choices') or []:
                text.append((choice.get('delta') or {}).get('content') or '')
                status = choice.get('finish_reason') or status
            if isinstance(event.get('response'), dict):
                status = reply_status(event['response']) or status
            if isinstance(delta, dict) and delta.get('stop_reason'):
                status = delta['stop_reason']
        return usage, ''.join(text), status


def reply_text(data: dict) -> str:
    """The answer text of a whole (not streamed) reply in any of the three formats."""
    parts = [
        part.get('text', '')
        for item in data.get('output') or []
        for part in item.get('content') or []
        if part.get('type') == 'output_text'
    ]
    parts += [block.get('text', '') for block in data.get('content') or [] if block.get('type') == 'text']
    parts += [(choice.get('message') or {}).get('content') or '' for choice in data.get('choices') or []]
    return ''.join(parts)


def reply_status(data: dict) -> str | None:
    """How the reply ended: Responses status (with the reason when incomplete), finish or stop reason."""
    if data.get('status'):
        reason = (data.get('incomplete_details') or {}).get('reason')
        return f"{data['status']} ({reason})" if reason else data['status']
    if data.get('stop_reason'):
        return data['stop_reason']
    return next((choice.get('finish_reason') for choice in data.get('choices') or []), None)


def cache_numbers(usage: dict) -> tuple[int | None, int | None, int | None]:
    """(read, written, whole prompt) in whichever fields the gateway reports; None where it reports none."""
    details = usage.get('input_tokens_details') or usage.get('prompt_tokens_details') or {}
    read = usage.get('cache_read_input_tokens', details.get('cached_tokens'))
    written = usage.get('cache_creation_input_tokens', details.get('cache_creation_tokens'))
    if 'prompt_tokens' in usage:
        total = usage['prompt_tokens']
    elif 'cache_read_input_tokens' in usage:  # Claude's format counts the uncached part only
        total = (usage.get('input_tokens') or 0) + (read or 0) + (written or 0)
    else:
        total = usage.get('input_tokens')
    return read, written, total


def probe(args) -> int:
    base_url, key = os.environ.get('NEWAPI_BASE_URL'), os.environ.get('NEWAPI_API_KEY')
    if not base_url or not key:
        print('Set NEWAPI_BASE_URL (ending in /v1) and NEWAPI_API_KEY first.', file=sys.stderr)
        return 2
    run_id = secrets.token_hex(4)
    system = system_prompt(run_id, args.size)
    shape = ', '.join(name for name, on in (('stream', args.stream), ('tools', args.tools), (f'effort {args.effort}', args.effort)) if on)
    print(f'run {run_id}  model {args.model}  system prompt ~{len(system) // 4:,} tokens  {shape or "plain"}\n')
    verdicts = {}
    show = lambda value: '-' if value is None else f'{value:,}'
    for fmt in args.formats:
        reads = []
        for rounds in range(1, args.turns + 1):
            path, body = build(fmt, args.model, f'[{fmt}] {system}', rounds, args)
            try:
                usage, reply, status = post(base_url, key, path, body)
            except urllib.error.HTTPError as error:
                print(f'{fmt:<10} #{rounds}  HTTP {error.code}: {error.read()[:300].decode("utf-8", "replace")}')
                break
            except (urllib.error.URLError, TimeoutError, RuntimeError) as error:
                print(f'{fmt:<10} #{rounds}  failed: {error}')
                break
            read, written, total = cache_numbers(usage)
            reads.append(read)
            details = usage.get('input_tokens_details') or {}
            backend = 'A' if 'cache_write_tokens' in details or 'attribution' in usage else 'B' if 'cache_creation_input_tokens' in usage else '?'
            share = f'{100 * (read or 0) / total:5.1f}%' if total else '    -'
            print(
                f'{fmt:<10} #{rounds:<2} usage-shape {backend}  prompt {show(total):>8}  read {show(read):>8} {share}  written {show(written):>8}'
                + (f'  {status}  reply {reply[:80]!r}  usage {json.dumps(usage)}' if args.verbose else '')
            )
            time.sleep(args.pause)
        later = reads[1:]
        verdicts[fmt] = 'no answer' if not later else 'reads cache' if any(later) else 'never reads cache'
        print()
    for fmt, verdict in verdicts.items():
        print(f'{fmt:<10} {verdict}')
    print('\nCheck the same requests in the new-api log too: it shows what was billed.')
    return 0


def _strip_markers(value):
    # A moving cache_control marker is not a prefix change.
    if isinstance(value, dict):
        return {k: _strip_markers(v) for k, v in value.items() if k != 'cache_control'}
    if isinstance(value, list):
        return [_strip_markers(v) for v in value]
    return value


def _pretty(value) -> list[str]:
    return json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True).splitlines()


def _short(value, limit=160) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= limit else text[:limit] + '…'


def compare(previous: dict, current: dict) -> list[str]:
    """Why `current` does not extend `previous`, as report lines; empty when it does."""
    a, b = _strip_markers(previous), _strip_markers(current)
    lines = []
    ignored = {'input', 'messages', 'stream', 'stream_options'}
    for key in sorted((set(a) | set(b)) - ignored):
        if a.get(key) != b.get(key):
            lines.append(f'  setting "{key}" changed: {_short(a.get(key))}  ->  {_short(b.get(key))}')
    conversation = 'input' if 'input' in a or 'input' in b else 'messages'
    old, new = a.get(conversation) or [], b.get(conversation) or []
    index = next((i for i, (x, y) in enumerate(zip(old, new)) if x != y), None)
    if index is None and len(new) < len(old):
        index = len(new)
    if index is not None:
        lines.append(f'  {conversation}[{index}] differs (of {len(old)} before, {len(new)} now):')
        before = _pretty(old[index]) if index < len(old) else ['<missing>']
        after = _pretty(new[index]) if index < len(new) else ['<missing>']
        diff = list(difflib.unified_diff(before, after, 'before', 'now', n=2, lineterm=''))
        lines.extend('    ' + line[:200] for line in diff[:40])
        if len(diff) > 40:
            lines.append(f'    … {len(diff) - 40} more diff lines')
    return lines


def diff(args) -> int:
    root = Path(args.folder)
    chats = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    if any(root.glob('*.json')):
        chats.insert(0, root)
    if not chats:
        print(f'No dumped requests under {root}.', file=sys.stderr)
        return 2
    for chat in chats:
        files = sorted(chat.glob('*.json'), key=lambda p: int(p.stem) if p.stem.isdigit() else 0)
        breaks = 0
        print(f'== {chat.name}: {len(files)} requests')
        for previous, current in zip(files, files[1:]):
            report = compare(json.loads(previous.read_text('utf-8')), json.loads(current.read_text('utf-8')))
            if report:
                breaks += 1
                print(f'{previous.name} -> {current.name}')
                print('\n'.join(report))
        print(f'   {breaks} of {max(len(files) - 1, 0)} follow-up requests change the earlier prefix\n')
    print('A regenerated or edited message changes the prefix on purpose; ignore breaks right after one.')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('probe', help='test caching through the gateway')
    p.add_argument('--model', required=True)
    p.add_argument('--formats', nargs='+', choices=FORMATS, default=list(FORMATS))
    p.add_argument('--pause', type=float, default=2.0, help='seconds between requests')
    p.add_argument('--stream', action='store_true', help='stream, as Open WebUI does')
    p.add_argument('--tools', action='store_true', help='offer a tool and put a tool call in each earlier turn')
    p.add_argument('--effort', help='reasoning effort to send, such as low or high')
    p.add_argument('--verbose', action='store_true', help='print the raw usage too')
    p.add_argument('--turns', type=int, default=3, choices=range(1, 13), metavar='1-12', help='requests per format (default 3)')
    p.add_argument('--size', type=int, help='system prompt size in thousands of tokens (default about 5)')
    p.set_defaults(run=probe)
    d = commands.add_parser('diff', help='compare request bodies dumped by Open WebUI')
    d.add_argument('folder')
    d.set_defaults(run=diff)
    args = parser.parse_args()
    return args.run(args)


if __name__ == '__main__':
    sys.exit(main())
