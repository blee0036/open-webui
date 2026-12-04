"""Built-in context compaction threshold menu for model families with a known context window.

Shown next to the reasoning effort preset (utils/reasoning_presets.py) in the model controls
menu while context compaction is on. A pick sets the request's compaction threshold, not a
provider parameter, and the administrator's token cap still bounds it. Models whose editor
sets a compaction threshold or its own model controls get no menu.
"""

import re

CONTROL_KEY = 'compact_token_threshold'

# Thresholds offered per context window, kept well below the window so the summary request
# and the reply still fit.
_LADDERS: dict[int, list[int]] = {
    1_000_000: [128_000, 252_000, 400_000, 600_000],
    400_000: [64_000, 128_000, 200_000, 300_000],
    256_000: [64_000, 128_000, 200_000],
    200_000: [64_000, 100_000, 150_000],
    128_000: [32_000, 64_000, 96_000],
}

# The threshold used until the user picks one. 1M models would otherwise fall back to the
# administrator's single threshold (80K by default), which compacts them far too early;
# 252K bounds the cost of each request while keeping a long working history.
# Other windows use the administrator's threshold.
_DEFAULTS: dict[int, int] = {1_000_000: 252_000}

# First match wins; None means no menu. Matched against the last path segment of the
# lowercased model id. Where a family's window varies or is unclear, the smaller one is used:
# a low threshold only compacts sooner, a high one can overflow.
_FAMILIES: list[tuple[re.Pattern, int | None]] = [
    # Claude 5 family, Opus 4.6-4.8 and Sonnet 4.6 take 1M; earlier Claude models 200K.
    (re.compile(r'^claude-([a-z]+-)?[56]'), 1_000_000),
    (re.compile(r'^claude-(opus-4-[678]|sonnet-4-6)'), 1_000_000),
    (re.compile(r'^claude-'), 200_000),
    # OpenAI: gpt-5.x 400K, its chat variants 128K; gpt-4.1 1M; gpt-4o 128K; o3/o4 200K.
    (re.compile(r'^gpt-5(\.\d+)?-chat'), 128_000),
    (re.compile(r'^gpt-5'), 400_000),
    (re.compile(r'^gpt-4\.1'), 1_000_000),
    (re.compile(r'^gpt-4o'), 128_000),
    (re.compile(r'^o[34](-|$)'), 200_000),
    # Gemini 2.5 and later text models 1M; image, speech and embedding models get no menu.
    (re.compile(r'^gemini-(2\.5|[34]).*(image|tts|audio|live|embedding)'), None),
    (re.compile(r'^gemini-(2\.5|[34])'), 1_000_000),
    (re.compile(r'^grok-4'), 256_000),
    (re.compile(r'^(deepseek|glm-)'), 128_000),
]


def _label(tokens: int) -> str:
    return f'{tokens // 1000}K'


def _context_window(model_id: str | None) -> int | None:
    if not model_id:
        return None
    name = model_id.lower().rsplit('/', 1)[-1]
    for pattern, window in _FAMILIES:
        if pattern.search(name):
            return window
    return None


def compaction_thresholds(model_id: str | None) -> list[int] | None:
    window = _context_window(model_id)
    return _LADDERS[window] if window else None


def compaction_control(*model_ids: str | None) -> dict:
    """The menu for the first id that matches a family, else {}."""
    for model_id in model_ids:
        window = _context_window(model_id)
        if window:
            thresholds = _LADDERS[window]
            default = _DEFAULTS.get(window)
            return {
                CONTROL_KEY: {
                    'label': 'Context compaction',
                    'description': (
                        'Summarize older messages once the conversation passes this size. '
                        'A lower limit costs less per message but keeps less detail.'
                    ),
                    'default': str(default) if default else None,
                    # No provider params: main.py takes the pick out before model controls are applied.
                    'options': {
                        str(tokens): {'label': _label(tokens), 'params': {}, 'threshold': tokens}
                        for tokens in thresholds
                    },
                }
            }
    return {}


def compaction_i18n(controls: dict) -> dict:
    """zh-CN labels in the shape localizeModelControls reads from info.meta.i18n."""
    if CONTROL_KEY not in controls:
        return {}
    return {
        'zh-CN': {
            f'model_controls.{CONTROL_KEY}.label': '上下文压缩',
            f'model_controls.{CONTROL_KEY}.description': '对话超过这个长度后，把较早的消息总结成摘要。阈值越低，每条消息越省钱，但保留的细节越少。',
        }
    }


def picked_threshold(control: dict | None, choice: object) -> int | None:
    """The threshold for a menu pick, else the menu's default, else None (the administrator's threshold)."""
    if not control:
        return None
    option = control['options'].get(choice) if isinstance(choice, str) else None
    option = option or control['options'].get(control.get('default') or '')
    return option['threshold'] if option else None
