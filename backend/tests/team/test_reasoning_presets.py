import pytest

from open_webui.utils import reasoning_presets
from open_webui.utils.models import apply_reasoning_preset
from open_webui.utils.payload import apply_model_controls
from open_webui.utils.compaction_presets import compaction_thresholds, picked_threshold
from open_webui.utils.reasoning_presets import COMPACTION_KEY, CONTROL_KEY, preset_controls, preset_levels


@pytest.mark.parametrize(
    'model_id, levels',
    [
        ('gpt-5', ['minimal', 'low', 'medium', 'high']),
        ('gpt-5-mini', ['minimal', 'low', 'medium', 'high']),
        ('gpt-5-2025-08-07', ['minimal', 'low', 'medium', 'high']),
        ('gpt-5.1', ['low', 'medium', 'high']),
        ('gpt-5.1-codex-max', ['low', 'medium', 'high', 'xhigh']),
        ('gpt-5.2', ['low', 'medium', 'high', 'xhigh']),
        ('gpt-5.2-pro', ['medium', 'high', 'xhigh']),
        ('openai/gpt-5.5', ['low', 'medium', 'high', 'xhigh']),
        ('gpt-5.6', ['low', 'medium', 'high', 'xhigh', 'max']),
        ('gpt-6', ['low', 'medium', 'high', 'xhigh', 'max']),
        ('claude-opus-5-5', ['low', 'medium', 'high', 'xhigh', 'max']),
        ('claude-sonnet-6', ['low', 'medium', 'high', 'xhigh', 'max']),
        ('gemini-3.1-pro', ['low', 'medium', 'high']),
        ('gemini-4-flash', ['low', 'medium', 'high']),
        ('deepseek-v4-pro', ['low', 'high', 'max']),
        ('deepseek-v4.1-flash', ['low', 'high', 'max']),
        ('glm-5.2', ['high', 'max']),
        ('glm-5.3-flash', ['low', 'high', 'max']),
        ('grok-4.5', ['low', 'medium', 'high']),
        ('grok-4.7-fast', ['low', 'medium', 'high', 'xhigh']),
    ],
)
def test_families(model_id, levels):
    assert preset_levels(model_id) == levels


@pytest.mark.parametrize(
    'model_id',
    [
        'gpt-5-pro',
        'gpt-5-chat-latest',
        'gpt-4o',
        'claude-opus-4-6',
        'gemini-3-pro-image',
        'grok-4-0709',
        'qwen-max',
        None,
    ],
)
def test_not_matched(model_id):
    assert preset_levels(model_id) is None


def test_disabled(monkeypatch):
    monkeypatch.setattr(reasoning_presets, 'ENABLE_REASONING_PRESETS', False)
    assert list(preset_controls('gpt-5.2')) == [COMPACTION_KEY]  # the compaction menu has its own switch


def test_model_list_gets_public_menu_with_zh_labels():
    model = {'id': 'claude-opus-5-5', 'owned_by': 'openai', 'info': {'meta': {}, 'params': {}}}
    apply_reasoning_preset(model)
    control = model['info']['params']['model_controls'][CONTROL_KEY]
    assert control['options']['max'] == {'label': 'Max'}  # no params leak to clients
    assert model['info']['meta']['i18n']['zh-CN'][f'model_controls.{CONTROL_KEY}.label'] == '思考强度'


def test_own_controls_and_excluded_models_untouched():
    own = {'id': 'gpt-5.2', 'info': {'params': {'model_controls': {'x': {'label': 'X', 'options': {}}}}}}
    apply_reasoning_preset(own)
    assert list(own['info']['params']['model_controls']) == ['x']
    for model in (
        {'id': 'gpt-5.2', 'pipe': {'type': 'pipe'}},
        {'id': 'gpt-5.2', 'owner_id': 'u'},
        {'id': 'gpt-5.2', 'owned_by': 'ollama'},
    ):
        apply_reasoning_preset(model)
        assert 'info' not in model


def test_workspace_model_uses_base_model():
    model = {'id': 'my-helper', 'info': {'base_model_id': 'deepseek-v4-pro', 'params': {}}}
    apply_reasoning_preset(model)
    assert list(model['info']['params']['model_controls'][CONTROL_KEY]['options']) == ['low', 'high', 'max']


def test_choice_becomes_reasoning_effort():
    params = apply_model_controls({}, preset_controls('gpt-5.2'), {CONTROL_KEY: 'xhigh'})
    assert params['custom_params'] == {'reasoning_effort': 'xhigh'}
    assert 'custom_params' not in apply_model_controls({}, preset_controls('gpt-5.2'), {})


@pytest.mark.parametrize(
    'model_id, thresholds',
    [
        ('claude-opus-5-5', [128_000, 252_000, 400_000, 600_000]),
        ('claude-sonnet-5-5', [128_000, 252_000, 400_000, 600_000]),
        ('claude-haiku-5-5', [128_000, 252_000, 400_000, 600_000]),
        ('claude-opus-4-6', [128_000, 252_000, 400_000, 600_000]),
        ('claude-haiku-4-5', [64_000, 100_000, 150_000]),
        ('gpt-5.2', [64_000, 128_000, 200_000, 300_000]),
        ('gpt-5-chat-latest', [32_000, 64_000, 96_000]),
        ('gpt-4.1-mini', [128_000, 252_000, 400_000, 600_000]),
        ('o3', [64_000, 100_000, 150_000]),
        ('gemini-3.1-pro', [128_000, 252_000, 400_000, 600_000]),
        ('grok-4.7-fast', [64_000, 128_000, 200_000]),
        ('deepseek-v4-pro', [32_000, 64_000, 96_000]),
    ],
)
def test_compaction_families(model_id, thresholds):
    assert compaction_thresholds(model_id) == thresholds


@pytest.mark.parametrize('model_id', ['gemini-3-pro-image', 'qwen-max', 'llama3', None])
def test_compaction_not_matched(model_id):
    assert compaction_thresholds(model_id) is None


def test_compaction_menu_on_model_list():
    model = {'id': 'claude-opus-5-5', 'owned_by': 'openai', 'info': {'meta': {}, 'params': {}}}
    apply_reasoning_preset(model)
    control = model['info']['params']['model_controls'][COMPACTION_KEY]
    assert control['options']['252000'] == {'label': '252K'}  # the threshold stays on the server
    assert control['default'] == '252000'
    assert model['info']['meta']['i18n']['zh-CN'][f'model_controls.{COMPACTION_KEY}.label'] == '上下文压缩'


def test_editor_threshold_replaces_compaction_menu():
    model = {'id': 'claude-opus-5-5', 'info': {'params': {'compact_token_threshold': 90_000}}}
    apply_reasoning_preset(model)
    assert list(model['info']['params']['model_controls']) == [CONTROL_KEY]


def test_compaction_pick():
    control = preset_controls('claude-opus-5-5')[COMPACTION_KEY]
    assert picked_threshold(control, '400000') == 400_000
    assert picked_threshold(control, '123') == 252_000  # no longer offered: the 1M default
    assert picked_threshold(control, None) == 252_000
    assert picked_threshold(None, '400000') is None
    # Smaller windows have no default of their own: the administrator's threshold applies.
    assert picked_threshold(preset_controls('gpt-5.2')[COMPACTION_KEY], None) is None
    # Picks never reach the provider as custom params.
    assert 'custom_params' not in apply_model_controls(
        {}, {k: v for k, v in preset_controls('claude-opus-5-5').items() if k != COMPACTION_KEY}, {}
    )
