"""Built-in parameters of the image model families we support, so an admin only adds a URL and a key.

Covers the GPT Image 2 series (2.5, 2.6, ...; OpenAI Images API) and the Nano Banana series (Gemini
generateContent, or the Images API of a gateway). Models are matched by series, so a new member works as
soon as a provider lists it.
Users pick an aspect ratio, a resolution, a quality and a count; this module turns those into what
each provider expects. Models it does not know keep their old behaviour.

Values are from the providers' model pages:
https://developers.openai.com/api/docs/guides/image-generation#size-and-quality-options
https://ai.google.dev/gemini-api/docs/image-generation#aspect-ratios-and-image-size
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field, replace

from PIL import Image

MAX_IMAGES = 4

# Width and height are multiples of 16 within 3840 px and 655,360-8,294,400 pixels.
GPT_IMAGE_SIZES = {
    '1K': {
        '1:1': '1024x1024',
        '3:2': '1536x1024',
        '2:3': '1024x1536',
        '4:3': '1344x1008',
        '3:4': '1008x1344',
        '16:9': '1536x864',
        '9:16': '864x1536',
    },
    '2K': {
        '1:1': '2048x2048',
        '3:2': '2304x1536',
        '2:3': '1536x2304',
        '4:3': '2304x1728',
        '3:4': '1728x2304',
        '16:9': '2560x1440',
        '9:16': '1440x2560',
    },
    '4K': {
        '1:1': '2880x2880',
        '3:2': '3504x2336',
        '2:3': '2336x3504',
        '4:3': '3264x2448',
        '3:4': '2448x3264',
        '16:9': '3840x2160',
        '9:16': '2160x3840',
    },
}

# The 1K sizes Nano Banana makes; 2K and 4K double them. Gateways that offer it on the Images API take a size.
NANO_BANANA_SIZES = {
    '1:1': (1024, 1024),
    '3:2': (1264, 848),
    '2:3': (848, 1264),
    '4:3': (1200, 896),
    '3:4': (896, 1200),
    '5:4': (1152, 928),
    '4:5': (928, 1152),
    '16:9': (1376, 768),
    '9:16': (768, 1376),
    '21:9': (1584, 672),
    '4:1': (2048, 512),
    '1:4': (512, 2048),
    '8:1': (3072, 384),
    '1:8': (384, 3072),
}

# The sizes every OpenAI compatible image model takes.
STANDARD_SIZES = {'1:1': '1024x1024', '3:2': '1536x1024', '2:3': '1024x1536'}


@dataclass(frozen=True)
class ImageParams:
    """What a model accepts. An empty tuple means the option is not sent."""

    family: str = ''
    aspect_ratios: tuple[str, ...] = ()
    resolutions: tuple[str, ...] = ()
    qualities: tuple[str, ...] = ()
    # What the provider uses when an option is left on automatic, for display.
    defaults: dict[str, str] = field(default_factory=dict)
    # A request makes one image whatever count it asks for, so several images take several requests.
    single: bool = False

    def public(self) -> dict:
        return {
            'aspect_ratios': list(self.aspect_ratios),
            'resolutions': list(self.resolutions),
            'qualities': list(self.qualities),
            'defaults': dict(self.defaults),
            'max_n': MAX_IMAGES,
        }

    def resolve(self, options: dict) -> dict[str, str]:
        """The requested options this model accepts. A ratio it lacks becomes the nearest one it has."""
        resolved = {}
        for key, accepted in (
            ('aspect_ratio', self.aspect_ratios),
            ('resolution', self.resolutions),
            ('quality', self.qualities),
        ):
            value = options.get(key) or ''
            if key == 'aspect_ratio' and value not in accepted:
                value = nearest_ratio(value, accepted)
            if value in accepted:
                resolved[key] = value
        return resolved


# GPT Image 2.5 and later take the two highest qualities; 2 does not.
GPT_IMAGE = ImageParams(
    family='gpt-image',
    aspect_ratios=tuple(GPT_IMAGE_SIZES['1K']),
    resolutions=tuple(GPT_IMAGE_SIZES),
    qualities=('low', 'medium', 'high', 'xhigh', 'max'),
)
GPT_IMAGE_2 = replace(GPT_IMAGE, qualities=('low', 'medium', 'high'))

NANO_BANANA = ImageParams(
    family='nano-banana',
    aspect_ratios=('1:1', '3:2', '2:3', '4:3', '3:4', '5:4', '4:5', '16:9', '9:16', '21:9'),
    resolutions=('1K', '2K', '4K'),
    defaults={'resolution': '1K'},
    single=True,
)
# Nano Banana 2, 2.1 and 3 also take banner shapes; Pro does not.
NANO_BANANA_WIDE = replace(NANO_BANANA, aspect_ratios=(*NANO_BANANA.aspect_ratios, '4:1', '1:4', '8:1', '1:8'))
# The first generation and the Lite models have one output size, so they are not sent a resolution.
NANO_BANANA_1K = replace(NANO_BANANA, resolutions=())

# Any other model on an OpenAI compatible connection.
OPENAI_OTHER = ImageParams(aspect_ratios=tuple(STANDARD_SIZES))

# connection types, model ID pattern, parameters; the first match wins.
_RULES = (
    (('openai',), re.compile(r'^gpt-image-2(?:-|$)'), GPT_IMAGE_2),
    (('openai',), re.compile(r'^gpt-image-(?:2\.|[3-9])'), GPT_IMAGE),
    (
        ('gemini', 'openai'),
        re.compile(r'^gemini-2\.5-flash-image|flash-lite-image|^nano-banana$|nano-banana-.*lite'),
        NANO_BANANA_1K,
    ),
    (('gemini', 'openai'), re.compile(r'nano-banana-[23](?!\d)|^gemini-3\.1-flash-image'), NANO_BANANA_WIDE),
    (('gemini', 'openai'), re.compile(r'nano-banana|^gemini-.*-image'), NANO_BANANA),
    (('openai',), re.compile(''), OPENAI_OTHER),
)

# The models the providers recommend, best first: the order of the picker, and the default is the first.
PRESET_MODELS = {
    'openai': (
        'gpt-image-2.6-sunburst',
        'gpt-image-2.6-flare',
        'gpt-image-2.5-sunburst',
        'gpt-image-2.5-flare',
        'gpt-image-2.5',
    ),
    'gemini': (
        'gemini-nano-banana-3',
        'gemini-nano-banana-2.1',
        'gemini-3-pro-image',
        'nano-banana-pro',
        'gemini-3.1-flash-image',
        'nano-banana-2',
        'gemini-3.1-flash-lite-image',
        'gemini-2.5-flash-image',
    ),
}

NO_PARAMS = ImageParams()


def _model_name(model: str) -> str:
    """The bare ID: gateways prefix it ('models/x', 'google/x')."""
    return (model or '').rsplit('/', 1)[-1].lower()


def get_image_params(connection_type: str, model: str) -> ImageParams:
    name = _model_name(model)
    return next(
        (params for kinds, pattern, params in _RULES if connection_type in kinds and pattern.search(name)), NO_PARAMS
    )


def is_preset_model(connection_type: str, model: str) -> bool:
    return bool(get_image_params(connection_type, model).family)


def is_image_model(model: str) -> bool:
    """Whether a model only makes images, so it is of no use as a chat model."""
    return _model_name(model).startswith(('gpt-image-', 'chatgpt-image-')) or is_preset_model('gemini', model)


def preset_order(model: str) -> tuple[int, str]:
    """Sorts a provider's model list the way PRESET_MODELS does: snapshots follow their model, others come last.

    Gateways often drop the 'gemini-' of an ID, so it does not count.
    """
    name = _model_name(model).removeprefix('gemini-')
    presets = [preset.removeprefix('gemini-') for models in PRESET_MODELS.values() for preset in models]
    return next((index for index, preset in enumerate(presets) if name.startswith(preset)), len(presets)), name


def ratio_value(ratio: str | None) -> float | None:
    """'16:9' or '1920x1080' as a number."""
    match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*[:x×]\s*(\d+(?:\.\d+)?)\s*', ratio or '')
    if not match or not float(match[1]) or not float(match[2]):
        return None
    return float(match[1]) / float(match[2])


def nearest_ratio(ratio: str | None, accepted: tuple[str, ...]) -> str:
    value = ratio_value(ratio)
    if not value or not accepted:
        return ''

    # 2:1 is as far from 1:1 as 1:2 is, so compare the larger of the two quotients.
    def distance(candidate: str) -> float:
        other = ratio_value(candidate)
        return max(other / value, value / other)

    return min(accepted, key=distance)


def get_image_ratio(data_url: str) -> str:
    """The dimensions of an image data URL as 'WIDTHxHEIGHT', or '' when it cannot be read."""
    try:
        with Image.open(io.BytesIO(base64.b64decode(data_url.split(',', 1)[1]))) as image:
            width, height = image.size
            if image.getexif().get(274) in (5, 6, 7, 8):  # EXIF orientations that swap the sides
                width, height = height, width
            return f'{width}x{height}'
    except Exception:
        return ''


def get_openai_size(model: str, options: dict, source_ratio: str = '') -> str | None:
    """The Images API `size` for resolved options, or None to let the model choose."""
    params = get_image_params('openai', model)
    ratio, resolution = options.get('aspect_ratio'), options.get('resolution')
    # Gateways give a Nano Banana edit without a size any shape, so it is sent the one of its source.
    if not ratio and not resolution and not (params.family == 'nano-banana' and source_ratio):
        return None

    ratio = ratio or nearest_ratio(source_ratio, params.aspect_ratios) or '1:1'
    if params.family == 'gpt-image':
        return GPT_IMAGE_SIZES[resolution or '1K'][ratio]
    if params.family == 'nano-banana':
        scale = {'2K': 2, '4K': 4}.get(resolution, 1)
        width, height = NANO_BANANA_SIZES[ratio]
        return f'{width * scale}x{height * scale}'
    return STANDARD_SIZES.get(ratio)


def get_gemini_payload(prompt: str, options: dict, images: list[str] | None = None) -> dict:
    """A generateContent request; `images` are data URLs."""
    parts: list[dict] = [{'text': prompt}]
    for image in images or []:
        header, data = image.split(',', 1)
        mime_type = header.removeprefix('data:').split(';')[0] or 'image/png'
        parts.append({'inlineData': {'mimeType': mime_type, 'data': data}})

    image_config = {}
    if options.get('aspect_ratio'):
        image_config['aspectRatio'] = options['aspect_ratio']
    if options.get('resolution'):
        image_config['imageSize'] = options['resolution']

    return {
        'contents': [{'role': 'user', 'parts': parts}],
        'generationConfig': {
            'responseModalities': ['TEXT', 'IMAGE'],
            **({'imageConfig': image_config} if image_config else {}),
        },
    }


def get_gemini_images(response: dict) -> list[str]:
    """The images of a generateContent reply as data URLs, without the interim ones the model thought with."""
    images = []
    for candidate in response.get('candidates') or []:
        for part in (candidate.get('content') or {}).get('parts') or []:
            if part.get('thought'):
                continue
            inline = part.get('inlineData') or part.get('inline_data') or {}
            if inline.get('data'):
                mime_type = inline.get('mimeType') or inline.get('mime_type') or 'image/png'
                images.append(f'data:{mime_type};base64,{inline["data"]}')
    return images


# An image written into the text: a data URL, a Markdown image, or nothing but a link.
_IMAGE_TEXT = re.compile(r'data:image/|!\[[^\]]*\]\(http|^https?://\S+$')


def get_gemini_refusal(response: dict) -> str:
    """Why a generateContent reply has no image, in words for the user."""
    feedback = response.get('promptFeedback') or {}
    candidate = next(iter(response.get('candidates') or []), {})
    reason = feedback.get('blockReason') or candidate.get('finishReason') or ''
    message = feedback.get('blockReasonMessage') or candidate.get('finishMessage') or ''
    if not message:
        parts = (candidate.get('content') or {}).get('parts') or []
        message = ' '.join(part['text'] for part in parts if part.get('text') and not part.get('thought')).strip()

    if _IMAGE_TEXT.search(message):
        # A gateway that asks its own upstream in the chat format. It drops the size and the image tokens we
        # bill by, so the image is no use to us; the Images API of such a gateway does work.
        return (
            'The gateway sent the image as text instead of an image. '
            'Use an OpenAI compatible image connection for this model, not a Gemini one.'
        )

    detail = 'The image model returned no image'
    if reason and reason != 'STOP':
        detail += f' ({reason})'
    return f'{detail}: {message[:300]}' if message else f'{detail}.'
