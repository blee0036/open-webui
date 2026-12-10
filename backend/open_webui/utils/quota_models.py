"""The models an administrator has to price: those the connections offer, by the ID they are charged as."""

from fastapi import Request
from open_webui.models.config import Config
from open_webui.models.users import UserModel
from open_webui.utils.images.connections import DEFAULT_IMAGE_MODELS, get_image_models
from open_webui.utils.images.presets import is_image_model, preset_order
from open_webui.utils.model_ids import strip_provider_model_prefix
from open_webui.utils.models import get_all_models


async def get_chat_model_ids(request: Request, user: UserModel) -> set[str]:
    """Connection models. A workspace model is charged as its base model, and pipes, arenas and routers call others."""
    if not request.app.state.MODELS:
        await get_all_models(request, user=user)
    config = await Config.get_many('openai.api_base_urls', 'openai.api_configs')
    urls, api_configs = config.get('openai.api_base_urls') or [], config.get('openai.api_configs') or {}

    ids = set()
    for model_id, model in (request.app.state.MODELS or {}).items():
        if model.get('owned_by') not in ('openai', 'ollama') or any(
            model.get(key) for key in ('pipe', 'arena', 'router', 'preset', 'owner_id')
        ):
            continue
        # The provider never sees the connection's prefix, and prices are looked up by the name it gets.
        idx = model.get('urlIdx')
        if isinstance(idx, int) and idx < len(urls):
            api_config = api_configs.get(str(idx), api_configs.get(urls[idx], {})) or {}
            model_id = strip_provider_model_prefix(model_id, api_config.get('prefix_id'))
        ids.add(model_id)
    return ids


async def get_image_model_ids(request: Request, user: UserModel) -> set[str]:
    if not await Config.get('image_generation.enable'):
        return set()
    ids = {
        model['model'] or DEFAULT_IMAGE_MODELS.get(model['connection'].get('type'), '')
        for model in await get_image_models(request, user, bypass_access=True)
    }
    # A ComfyUI workflow or an AUTOMATIC1111 server may pick the model, which is not known up front.
    return ids - {''}


async def get_billed_models(request: Request, user: UserModel) -> list[dict]:
    """``{'model_id', 'kind': 'image' | 'chat'}`` of every model, image models first."""
    chat, image = await get_chat_model_ids(request, user), await get_image_model_ids(request, user)
    image |= {model_id for model_id in chat if is_image_model(model_id)}
    return [
        *({'model_id': model_id, 'kind': 'image'} for model_id in sorted(image, key=preset_order)),
        *({'model_id': model_id, 'kind': 'chat'} for model_id in sorted(chat - image, key=str.lower)),
    ]
