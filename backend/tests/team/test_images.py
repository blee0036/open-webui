"""Image generation and editing against a local stand-in for new-api; no external model or credentials are used."""

import base64
import io
import json
from types import SimpleNamespace

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from fastapi import FastAPI, HTTPException, Request
from open_webui.internal.db import get_async_db
from open_webui.models.access_grants import AccessGrants
from open_webui.models.auths import Auth
from open_webui.models.chats import Chat
from open_webui.models.config import Config
from open_webui.models.files import File, Files
from open_webui.models.folders import Folder
from open_webui.models.team import QuotaEntry, QuotaPlan
from open_webui.models.users import User, UserModel
from open_webui.routers import files as files_router
from open_webui.routers.image_library import get_library, get_thumbnail
from open_webui.routers.images import CreateImageForm, EditImageForm, image_edits, image_generations
from open_webui.tools.builtin import generate_image
from open_webui.utils.access_control.files import has_access_to_file
from open_webui.utils.images.connections import get_image_models, get_image_request_options
from open_webui.utils.images.presets import (
    GPT_IMAGE_SIZES,
    get_image_params,
    get_openai_size,
    is_preset_model,
    preset_order,
    nearest_ratio,
)
from open_webui.utils.session_pool import close_session
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import select


def picture(color='red', size=(48, 32), format='PNG'):
    output = io.BytesIO()
    Image.new('RGB', size, color).save(output, format=format)
    return base64.b64encode(output.getvalue()).decode()


@pytest_asyncio.fixture
async def provider():
    """new-api as the app sees it: `calls` holds each request it received."""
    calls = []

    def gemini_reply(prompt):
        image = {'inlineData': {'mimeType': 'image/jpeg', 'data': picture('blue', format='JPEG')}}
        usage = {'promptTokenCount': 10, 'candidatesTokenCount': 1120, 'totalTokenCount': 1130}
        if prompt == 'blocked':
            return {'candidates': [{'finishReason': 'IMAGE_SAFETY', 'finishMessage': 'Unsafe image.'}]}
        if prompt == 'prompt blocked':
            return {'promptFeedback': {'blockReason': 'PROHIBITED_CONTENT'}}
        if prompt == 'words':
            return {'candidates': [{'content': {'parts': [{'text': 'I cannot draw that.'}]}, 'finishReason': 'STOP'}]}
        if prompt == 'markdown':
            text = f'![image](data:image/jpeg;base64,{image["inlineData"]["data"]})'
            return {'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': 'STOP'}]}
        if prompt == 'link':
            text = 'https://images.test.invalid/cat.png'
            return {'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': 'STOP'}]}
        if prompt == 'thinking':
            parts = [{'thought': True, **image}, {'text': 'Done'}, image]
        else:
            parts = [image]
        return {'candidates': [{'content': {'parts': parts}, 'finishReason': 'STOP'}], 'usageMetadata': usage}

    async def generate(request):
        body = await request.json()
        calls.append({'path': request.path, **body})
        if body['prompt'] == 'empty':
            return web.json_response({'data': []})
        if body['prompt'] == 'link':
            return web.json_response({'data': [{'url': f'{url}/picture.png', 'revised_prompt': None}]})
        if body['prompt'] == 'half' and len(calls) % 2 == 0:
            return web.json_response({'error': {'message': 'bad luck'}}, status=400)
        return web.json_response(
            {
                'data': [{'b64_json': picture(), 'url': ''} for _ in range(body['n'])],
                'usage': {'input_tokens': 1, 'output_tokens': 2},
            }
        )

    async def edit(request):
        fields, images = {}, []
        async for part in await request.multipart():
            if part.filename:
                images.append((part.name, part.filename.rsplit('.', 1)[1], len(await part.read())))
            else:
                fields[part.name] = await part.text()
        calls.append({'path': request.path, 'images': images, **fields})
        return web.json_response({'data': [{'b64_json': picture('green')}]})

    async def link(request):
        return web.Response(body=base64.b64decode(picture('blue')), content_type='image/png')

    async def gemini(request):
        body = await request.json()
        prompt = body['contents'][0]['parts'][0]['text']
        calls.append({'path': request.path, 'key': request.headers.get('x-goog-api-key'), **body})
        if prompt == 'half' and len(calls) % 2 == 0:
            return web.json_response({'error': {'message': 'bad luck'}}, status=400)
        return web.json_response(gemini_reply(prompt))

    async def models(request):
        ids = ['gpt-6-mini', 'gpt-image-2.5-flare', 'gpt-image-2.6-sunburst', 'gemini-nano-banana-3', 'tts-1']
        return web.json_response({'data': [{'id': id} for id in ids]})

    async def gemini_models(request):
        ids = ['gemini-3-flash', 'gemini-3-pro-image-preview', 'nano-banana-next', 'models/gemini-nano-banana-3']
        return web.json_response({'models': [{'name': id} for id in ids]})

    app = web.Application()
    app.router.add_post('/v1/images/generations', generate)
    app.router.add_post('/v1/images/edits', edit)
    app.router.add_get('/picture.png', link)
    app.router.add_get('/v1/models', models)
    app.router.add_post('/v1beta/models/{call}', gemini)
    app.router.add_get('/v1beta/models', gemini_models)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '127.0.0.1', 0)
    await site.start()
    url = f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}'
    try:
        yield SimpleNamespace(url=url, calls=calls)
    finally:
        await close_session()
        await runner.cleanup()


EVERYONE = {'principal_type': 'user', 'principal_id': '*', 'permission': 'read'}


async def connect(provider, kind, model_ids=()):
    await Config.upsert(
        {
            'image_generation.enable': True,
            'images.edit.enable': True,
            'images.connections': [
                {
                    'id': f'{kind}-{len(model_ids)}',
                    'type': kind,
                    'name': kind,
                    'url': f'{provider.url}/{"v1" if kind == "openai" else "v1beta"}',
                    'key': 'fake-key',
                    'config': {'enable': True, 'model_ids': list(model_ids), 'access_grants': [EVERYONE]},
                }
            ],
        }
    )


async def member(identifier, role='admin'):
    async with get_async_db() as db:
        row = User(
            id=identifier,
            name=identifier,
            email=identifier + '@test.invalid',
            role=role,
            last_active_at=0,
            created_at=0,
            updated_at=0,
        )
        db.add(row)
        db.add(Auth(id=identifier, email=row.email, password='unused', active=True))
        await db.commit()
        return UserModel.model_validate(row)


def request():
    app = FastAPI()
    app.include_router(files_router.router, prefix='/api/v1/files')
    return Request(
        {
            'type': 'http',
            'method': 'POST',
            'scheme': 'http',
            'path': '/',
            'headers': [],
            'app': app,
            'query_string': b'',
            'server': ('testserver', 80),
        }
    )


async def meter():
    async with get_async_db() as db:
        db.add(
            QuotaPlan(
                id='default',
                name='Default',
                unit='requests',
                allowance=100,
                reset={'kind': 'month', 'timezone': 'Asia/Singapore'},
                created_at=0,
                updated_at=0,
            )
        )
        await db.commit()
    await Config.upsert({'team.quota.enabled': True, 'team.quota.default_plan_id': 'default'})


async def ledger():
    async with get_async_db() as db:
        return (await db.execute(select(QuotaEntry))).scalars().all()


def test_every_size_is_one_the_model_accepts():
    for sizes in GPT_IMAGE_SIZES.values():
        for ratio, size in sizes.items():
            width, height = map(int, size.split('x'))
            assert width % 16 == 0 and height % 16 == 0, size
            assert max(width, height) <= 3840 and 655_360 <= width * height <= 8_294_400, size
            assert nearest_ratio(size, tuple(sizes)) == ratio, size


@pytest.mark.parametrize(
    'connection, model, family, resolutions, best_quality',
    [
        ('openai', 'gpt-image-2', 'gpt-image', 3, 'high'),
        ('openai', 'gpt-image-2.5-flare-2026-09-08', 'gpt-image', 3, 'max'),
        ('openai', 'gpt-image-2.6-sunburst', 'gpt-image', 3, 'max'),
        ('openai', 'gpt-image-2.6-something-new', 'gpt-image', 3, 'max'),
        ('openai', 'openai/gpt-image-2.6-flare', 'gpt-image', 3, 'max'),
        ('openai', 'gpt-image-1.5', '', 0, None),
        ('openai', 'gemini-nano-banana-3', 'nano-banana', 3, None),
        ('gemini', 'gemini-nano-banana-3', 'nano-banana', 3, None),
        ('gemini', 'models/gemini-nano-banana-2.1', 'nano-banana', 3, None),
        ('gemini', 'nano-banana-pro-preview', 'nano-banana', 3, None),
        ('gemini', 'gemini-3-pro-image-preview', 'nano-banana', 3, None),
        ('gemini', 'gemini-3.1-flash-image', 'nano-banana', 3, None),
        ('gemini', 'gemini-3.1-flash-lite-image', 'nano-banana', 0, None),
        ('gemini', 'gemini-2.5-flash-image', 'nano-banana', 0, None),
        ('gemini', 'gemini-3-flash', '', 0, None),
        ('gemini', 'imagen-4.0-generate-001', '', 0, None),
        ('comfyui', 'gpt-image-2.6-flare', '', 0, None),
    ],
)
def test_models_are_matched_by_series(connection, model, family, resolutions, best_quality):
    params = get_image_params(connection, model)
    assert params.family == family and is_preset_model(connection, model) == bool(family)
    assert len(params.resolutions) == resolutions
    assert (params.qualities[-1] if params.qualities else None) == best_quality


def test_models_a_gateway_names_without_the_vendor_prefix():
    gpt = [
        'gpt-image-2.6-sunburst',
        'gpt-image-2.6-flare',
        'gpt-image-2.5-sunburst',
        'gpt-image-2.5-flare',
        'gpt-image-2.5',
    ]
    nano = ['nano-banana-3', 'nano-banana-2.1', 'nano-banana-pro', 'nano-banana-2']
    for connection, names in (('openai', gpt + nano), ('gemini', nano)):
        assert (
            sorted((name for name in sorted(gpt + nano) if is_preset_model(connection, name)), key=preset_order)
            == names
        )

    for name in gpt:
        assert get_image_params('openai', name).qualities == ('low', 'medium', 'high', 'xhigh', 'max')
    for name in nano:
        params = get_image_params('gemini', name)
        assert get_image_params('openai', name) == params
        assert params.resolutions == ('1K', '2K', '4K') and params.defaults == {'resolution': '1K'}
        # Pro has no banner shapes and gets the nearest one.
        banner = '21:9' if name == 'nano-banana-pro' else '4:1'
        assert params.resolve({'aspect_ratio': '4:1'}) == {'aspect_ratio': banner}


def test_options_become_a_size():
    model = 'gpt-image-2.6-sunburst'
    resolve = get_image_params('openai', model).resolve
    assert get_openai_size(model, resolve({})) is None
    assert get_openai_size(model, resolve({'aspect_ratio': '16:9'})) == '1536x864'
    assert get_openai_size(model, resolve({'aspect_ratio': '16:9', 'resolution': '4K'})) == '3840x2160'
    # A resolution alone keeps the shape of the edited image.
    assert get_openai_size(model, resolve({'resolution': '2K'}), '900x1600') == '1440x2560'
    assert get_openai_size(model, resolve({'resolution': '2K'})) == '2048x2048'
    # What the model lacks becomes the nearest, or is left out.
    assert resolve({'aspect_ratio': '21:9', 'resolution': '8K', 'quality': 'best'}) == {'aspect_ratio': '16:9'}
    assert get_openai_size('some-model', get_image_params('openai', 'some-model').resolve({'resolution': '4K'})) is None

    model = 'nano-banana-3'
    params = get_image_params('openai', model)
    assert get_openai_size(model, {}) is None
    assert get_openai_size(model, {'aspect_ratio': '16:9'}) == '1376x768'
    assert get_openai_size(model, {'aspect_ratio': '9:16', 'resolution': '2K'}) == '1536x2752'
    # An edit always has the shape of its source, which gateways do not keep by themselves.
    assert get_openai_size(model, {}, '900x1600') == '768x1376'
    assert get_openai_size(model, {'resolution': '4K'}, '4000x1000') == '8192x2048'
    for ratio in params.aspect_ratios:
        for resolution in params.resolutions:
            size = get_openai_size(model, {'aspect_ratio': ratio, 'resolution': resolution})
            assert nearest_ratio(size, params.aspect_ratios) == ratio


def test_the_users_pick_wins_over_the_chat_models():
    def picked(**options):
        return {'features': {'image_generation': options}}

    asked = {'size': '1536x1024', 'aspect_ratio': None, 'n': 3}
    assert get_image_request_options({'features': {'image_generation': True}}, **asked) == asked
    assert get_image_request_options(picked(aspect_ratio='1:1', n=2), **asked) == {
        'size': None,
        'aspect_ratio': '1:1',
        'n': 2,
    }
    # The asked shape still counts when only the resolution was picked.
    assert get_image_request_options(picked(resolution='2K', n=1), **asked) == {
        'size': None,
        'aspect_ratio': '1536x1024',
        'resolution': '2K',
        'n': 3,
    }
    assert get_image_request_options(picked(n=99))['n'] == 4
    with pytest.raises(ValidationError):
        CreateImageForm(prompt='x', n=5)


@pytest.mark.asyncio
async def test_connections_list_their_image_models(provider):
    user = await member('admin')
    await connect(provider, 'openai')
    models = await get_image_models(request(), user)
    listed = ['gpt-image-2.6-sunburst', 'gpt-image-2.5-flare', 'gemini-nano-banana-3']
    assert [model['model'] for model in models] == listed
    assert models[0]['options']['resolutions'] == ['1K', '2K', '4K'] and models[0]['options']['max_n'] == 4
    [openai] = await Config.get('images.connections')

    await connect(provider, 'gemini')
    [gemini] = await Config.get('images.connections')
    models = await get_image_models(request(), user)
    assert [model['model'] for model in models] == [
        'gemini-nano-banana-3',
        'gemini-3-pro-image-preview',
        'nano-banana-next',
    ]
    assert models[0]['options']['defaults'] == {'resolution': '1K'}

    # With both connections, Nano Banana is listed once, unless the admin named it on the other one.
    await Config.upsert({'images.connections': [openai, gemini]})
    names = [(model['connection_id'], model['model']) for model in await get_image_models(request(), user)]
    assert names[:3] == [
        ('openai-0', 'gpt-image-2.6-sunburst'),
        ('openai-0', 'gpt-image-2.5-flare'),
        ('gemini-0', 'gemini-nano-banana-3'),
    ]
    openai['config']['model_ids'] = ['gemini-nano-banana-3']
    await Config.upsert({'images.connections': [openai, gemini]})
    names = [(model['connection_id'], model['model']) for model in await get_image_models(request(), user)]
    assert names[:2] == [('openai-0', 'gemini-nano-banana-3'), ('gemini-0', 'gemini-nano-banana-3')]


@pytest.mark.asyncio
async def test_gpt_image_generation_and_edit(provider):
    user = await member('admin')
    await connect(provider, 'openai', ['gpt-image-2.6-flare'])
    form = CreateImageForm(prompt='cat', aspect_ratio='9:16', resolution='2K', quality='high', n=2)
    images = await image_generations(request(), form, user=user)
    assert len(images) == 2 and all(image['content_type'] == 'image/png' for image in images)
    call = provider.calls.pop()
    assert call == {
        'path': '/v1/images/generations',
        'model': 'gpt-image-2.6-flare',
        'prompt': 'cat',
        'n': 2,
        'size': '1440x2560',
        'quality': 'high',
    }

    sources = [images[0]['url'], images[1]['id']]
    form = EditImageForm(prompt='dog', image=sources, resolution='2K')
    edited = await image_edits(request(), form, user=user)
    call = provider.calls.pop()
    assert call['size'] == '2304x1536'  # the shape of the 48x32 source
    assert [(name, extension) for name, extension, _ in call['images']] == [('image[]', 'png')] * 2
    assert 'response_format' not in call

    file = await Files.get_file_by_id(edited[0]['id'])
    assert file.meta['data'] == {
        'kind': 'generated_image',
        'model': 'gpt-image-2.6-flare',
        'prompt': 'dog',
        'resolution': '2K',
    }

    with pytest.raises(HTTPException, match='no image'):
        await image_generations(request(), CreateImageForm(prompt='empty'), user=user)


@pytest.mark.asyncio
async def test_nano_banana_generation_and_edit(provider):
    user = await member('admin')
    await connect(provider, 'gemini', ['gemini-nano-banana-3'])
    form = CreateImageForm(prompt='cat', aspect_ratio='16:9', resolution='4K')
    [image] = await image_generations(request(), form, user=user)
    assert image['content_type'] == 'image/jpeg' and image['name'].endswith('.jpg')
    call = provider.calls.pop()
    assert call['path'] == '/v1beta/models/gemini-nano-banana-3:generateContent' and call['key'] == 'fake-key'
    assert call['generationConfig'] == {
        'responseModalities': ['TEXT', 'IMAGE'],
        'imageConfig': {'aspectRatio': '16:9', 'imageSize': '4K'},
    }

    edited = await image_edits(request(), EditImageForm(prompt='thinking', image=image['url']), user=user)
    assert len(edited) == 1  # not the interim image
    call = provider.calls.pop()
    assert 'imageConfig' not in call['generationConfig']
    assert call['contents'][0]['parts'][1]['inlineData']['mimeType'] == 'image/jpeg'
    file = await Files.get_file_by_id(edited[0]['id'])
    assert len(json.dumps(file.meta)) < 1000  # the source images stay out of it

    # An exact size from the chat model becomes the nearest shape.
    await image_generations(request(), CreateImageForm(prompt='cat', size='1536x1024'), user=user)
    assert provider.calls.pop()['generationConfig']['imageConfig'] == {'aspectRatio': '3:2'}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'prompt, message',
    [
        ('blocked', r'IMAGE_SAFETY.*Unsafe image'),
        ('prompt blocked', 'PROHIBITED_CONTENT'),
        ('markdown', 'OpenAI compatible image connection'),
        ('link', 'OpenAI compatible image connection'),
        ('words', 'I cannot draw that'),
    ],
)
async def test_a_refusal_is_explained_and_asked_once(provider, prompt, message):
    user = await member('admin')
    await connect(provider, 'gemini', ['gemini-nano-banana-3'])
    await meter()
    with pytest.raises(HTTPException, match=message):
        await image_generations(request(), CreateImageForm(prompt=prompt), user=user)
    assert len(provider.calls) == 1 and len(await ledger()) == 1


@pytest.mark.asyncio
async def test_several_nano_banana_images_are_several_requests(provider):
    user = await member('admin')
    await connect(provider, 'gemini', ['gemini-nano-banana-3'])
    await meter()
    images = await image_generations(request(), CreateImageForm(prompt='cat', n=4), user=user)
    assert len(images) == 4 and len(provider.calls) == 4
    entries = await ledger()
    assert len(entries) == 4 and {entry.state for entry in entries} == {'settled'}

    provider.calls.clear()
    images = await image_generations(request(), CreateImageForm(prompt='half', n=4), user=user)
    assert len(images) == 2 and len(provider.calls) == 4


@pytest.mark.asyncio
async def test_nano_banana_on_an_openai_compatible_connection(provider):
    """Gateways whose own upstream answers generateContent with text serve it on the Images API instead."""
    user = await member('admin')
    await connect(provider, 'openai', ['nano-banana-3'])
    await meter()

    # One request makes one image, so each is asked for on its own.
    form = CreateImageForm(prompt='cat', aspect_ratio='9:16', resolution='2K', quality='high', n=3)
    images = await image_generations(request(), form, user=user)
    assert len(images) == 3 and len(provider.calls) == 3 and len(await ledger()) == 3
    for call in provider.calls:
        assert call == {
            'path': '/v1/images/generations',
            'model': 'nano-banana-3',
            'prompt': 'cat',
            'n': 1,
            'size': '1536x2752',
            'response_format': 'b64_json',
        }

    # One that fails does not lose the others.
    provider.calls.clear()
    assert len(await image_generations(request(), CreateImageForm(prompt='half', n=4), user=user)) == 2

    # An edit keeps the shape of its source, which is sent with every request.
    provider.calls.clear()
    form = EditImageForm(prompt='dog', image=[images[0]['url'], images[1]['id']], n=2)
    assert len(await image_edits(request(), form, user=user)) == 2
    assert len(provider.calls) == 2
    for call in provider.calls:
        assert call['size'] == '1264x848' and 'n' not in call
        assert [name for name, _, size in call['images'] if size] == ['image[]'] * 2


@pytest.mark.asyncio
async def test_an_image_sent_as_a_link_is_saved(provider, monkeypatch):
    # The stand-in is on this machine, where links may not lead.
    monkeypatch.setattr('open_webui.routers.images.validate_url', lambda url: True)
    monkeypatch.setattr('open_webui.routers.images.get_ssrf_safe_session', aiohttp.ClientSession)
    user = await member('admin')
    await connect(provider, 'openai', ['nano-banana-3'])
    [image] = await image_generations(request(), CreateImageForm(prompt='link'), user=user)
    file = await Files.get_file_by_id(image['id'])
    assert image['content_type'] == 'image/png' and file.meta['size'] > 0


async def add_chat(identifier, user_id, **values):
    async with get_async_db() as db:
        db.add(
            Chat(
                id=identifier,
                user_id=user_id,
                title=identifier,
                chat={'history': {'messages': {'reply': {'id': 'reply', 'role': 'assistant'}}}, 'messages': []},
                meta={},
                archived=False,
                created_at=0,
                updated_at=0,
                **values,
            )
        )
        await db.commit()


async def draw(user, chat_id, prompt='cat', **arguments):
    result = await generate_image(
        prompt,
        **arguments,
        __request__=request(),
        __user__=user.model_dump(),
        __chat_id__=chat_id,
        __message_id__='reply',
        __metadata__={'features': {'image_generation': {'model': '', 'aspect_ratio': '3:4'}}},
    )
    return json.loads(result)


@pytest.mark.asyncio
async def test_project_members_can_open_images_made_in_a_project_chat(provider):
    owner, alice, bob, carol = [await member(name, 'user') for name in ('owner', 'alice', 'bob', 'carol')]
    await connect(provider, 'gemini', ['gemini-nano-banana-3'])
    async with get_async_db() as db:
        db.add(Folder(id='project', user_id=owner.id, name='P', kind='project', created_at=0, updated_at=0))
        await db.commit()
    await AccessGrants.set_access_grants(
        'folder',
        'project',
        [{'principal_type': 'user', 'principal_id': id, 'permission': 'read'} for id in ('alice', 'bob')],
    )
    await add_chat('shared', alice.id, folder_id='project', visibility='project')

    result = await draw(alice, 'shared')
    assert result['status'] == 'success', result
    assert provider.calls[-1]['generationConfig']['imageConfig'] == {'aspectRatio': '3:4'}
    id = result['images'][0]['id']
    assert await has_access_to_file(id, 'read', bob)
    assert await has_access_to_file(id, 'read', owner)
    assert not await has_access_to_file(id, 'read', carol)
    assert not await has_access_to_file(id, 'write', bob)


@pytest.mark.asyncio
async def test_the_tool_reports_a_refusal(provider):
    user = await member('admin')
    await connect(provider, 'gemini', ['gemini-nano-banana-3'])
    assert 'IMAGE_SAFETY' in (await draw(user, 'temporary:x', 'blocked'))['error']
    assert len((await draw(user, 'temporary:x', n=3))['images']) == 3


@pytest.mark.asyncio
async def test_library_lists_the_users_own_images(provider):
    user, other = await member('admin'), await member('other')
    await connect(provider, 'gemini', ['gemini-nano-banana-3'])
    await add_chat('mine', user.id)
    made = [(await draw(user, 'mine', f'cat_{index}'))['images'][0]['id'] for index in range(3)]
    await draw(user, 'temporary:x', 'secret')
    await draw(other, 'temporary:y', 'other')
    loose = (await image_generations(request(), CreateImageForm(prompt='100% dog'), user=user))[0]['id']
    async with get_async_db() as db:
        # An image from before they were labelled, and a file that is not one.
        db.add(File(id='old', user_id=user.id, filename='generated-image.png', meta={}, created_at=5, updated_at=5))
        db.add(File(id='upload', user_id=user.id, filename='cat.png', meta={'data': {}}, created_at=6, updated_at=6))
        await db.commit()

    async def library(**query):
        async with get_async_db() as db:
            return await get_library(**{'before': None, 'q': '', 'limit': 30, **query}, user=user, db=db)

    page = await library()
    assert {item.id for item in page.items} == {*made, loose, 'old'} and page.next is None
    assert page.items[-1].id == 'old'
    chats = {item.id: item.chat_id for item in page.items}
    assert chats[made[0]] == 'mine' and chats[loose] is None and chats['old'] is None
    assert {item.model for item in page.items if item.id in made} == {'gemini-nano-banana-3'}

    # Every image exactly once, though several share a second.
    seen, before = [], None
    while True:
        page = await library(limit=2, before=before)
        seen += [item.id for item in page.items]
        before = page.next
        if not before:
            break
    assert len(seen) == len(set(seen)) == 5

    assert {item.id for item in (await library(q='CAT_')).items} == set(made)
    assert {item.id for item in (await library(q='100%')).items} == {loose}
    with pytest.raises(HTTPException):
        await library(before='nonsense')


@pytest.mark.asyncio
async def test_thumbnail_is_small_and_private(provider):
    user, stranger = await member('admin', 'user'), await member('stranger', 'user')
    await connect(provider, 'gemini', ['gemini-nano-banana-3'])
    [image] = await image_generations(request(), CreateImageForm(prompt='cat'), user=user)
    async with get_async_db() as db:
        response = await get_thumbnail(image['id'], user=user, db=db)
        assert response.media_type == 'image/webp'
        assert Image.open(io.BytesIO(response.body)).size == (48, 32)
        with pytest.raises(HTTPException) as error:
            await get_thumbnail(image['id'], user=stranger, db=db)
        assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_models_to_price_are_listed_by_the_id_they_are_charged_as(provider):
    from open_webui.utils.quota_models import get_billed_models

    admin = await member('admin')
    await connect(provider, 'openai', ['gpt-image-2.6-flare', 'nano-banana-3'])
    await Config.upsert(
        {
            'openai.api_base_urls': ['https://a.invalid', 'https://b.invalid'],
            'openai.api_configs': {'1': {'prefix_id': 'b'}},
        }
    )
    asked = request()
    asked.app.state.MODELS = {
        'gpt-x': {'owned_by': 'openai', 'urlIdx': 0},
        'b.gpt-y': {'owned_by': 'openai', 'urlIdx': 1},
        'local': {'owned_by': 'ollama'},
        # The chat connection lists an image model too.
        'gpt-image-2.5-flare': {'owned_by': 'openai', 'urlIdx': 0},
        # These are charged as the models they call.
        'assistant': {'owned_by': 'openai', 'preset': True},
        'my-pipe': {'owned_by': 'openai', 'pipe': {'type': 'pipe'}},
        'arena-model': {'owned_by': 'arena', 'arena': True},
        'auto': {'owned_by': 'router', 'router': True},
    }
    models = await get_billed_models(asked, admin)
    assert [model['model_id'] for model in models if model['kind'] == 'image'] == [
        'gpt-image-2.6-flare',
        'gpt-image-2.5-flare',
        'nano-banana-3',
    ]
    assert [model['model_id'] for model in models if model['kind'] == 'chat'] == ['gpt-x', 'gpt-y', 'local']

    # Nobody can use the image connections while image generation is off.
    await Config.upsert({'image_generation.enable': False})
    models = await get_billed_models(asked, admin)
    assert [model['model_id'] for model in models if model['kind'] == 'image'] == ['gpt-image-2.5-flare']


@pytest.mark.asyncio
async def test_chat_connections_make_images_when_no_image_connection_is_added(provider):
    admin, user = await member('admin'), await member('user', role='user')
    await Config.upsert(
        {
            'image_generation.enable': True,
            'openai.enable': True,
            'openai.api_base_urls': [f'{provider.url}/v1', f'{provider.url}/v1', 'https://down.invalid/v1'],
            'openai.api_keys': ['fake-key', 'other-key', 'down'],
            'openai.api_configs': {'2': {'enable': False}},
        }
    )

    async def listed(who):
        return [(model['connection_id'], model['model']) for model in await get_image_models(request(), who)]

    # Outside team mode an image connection stays a deliberate choice.
    assert await listed(admin) == []
    await Config.upsert({'team.enabled': True})
    everything = [
        ('chat-0', 'gpt-image-2.6-sunburst'),
        ('chat-0', 'gpt-image-2.5-flare'),
        ('chat-0', 'gemini-nano-banana-3'),
    ]
    assert await listed(user) == everything
    images = await image_generations(request(), CreateImageForm(prompt='cat', model='gpt-image-2.5-flare'), user=admin)
    assert len(images) == 1 and provider.calls[-1]['model'] == 'gpt-image-2.5-flare'

    # A connection limited to some models offers the image models among them, or none.
    await Config.upsert(
        {
            'openai.api_configs': {
                '0': {'model_ids': ['gpt-x']},
                '1': {'model_ids': ['gpt-x', 'nano-banana-3']},
                '2': {'enable': False},
            }
        }
    )
    assert await listed(user) == [('chat-1', 'nano-banana-3')]

    # Any image connection, even one the user may not use, puts the administrator in charge.
    await connect(provider, 'openai', ['gpt-image-2.6-flare'])
    [connection] = await Config.get('images.connections')
    connection['config']['access_grants'] = []
    await Config.upsert({'images.connections': [connection]})
    assert await listed(user) == []


@pytest.mark.asyncio
async def test_an_image_that_cannot_be_read_is_sent_as_a_note(provider):
    from open_webui.utils.middleware import convert_url_images_to_base64

    user = await member('admin')
    await connect(provider, 'openai', ['gpt-image-2.6-flare'])
    [image] = await image_generations(request(), CreateImageForm(prompt='cat'), user=user)
    deleted = '/api/v1/files/6327d877-fffb-4d80-b5de-d62ccdc2e027/content'
    form = {
        'messages': [
            {
                'role': 'user',
                'content': [
                    {'type': 'text', 'text': 'look'},
                    {'type': 'image_url', 'image_url': {'url': image['url']}},
                    {'type': 'image_url', 'image_url': {'url': deleted}},
                    {'type': 'image_url', 'image_url': {'url': 'https://images.test.invalid/cat.png'}},
                ],
            },
            {
                'role': 'tool',
                'content': [{'type': 'input_text', 'text': 'ok'}, {'type': 'input_image', 'image_url': deleted}],
            },
        ]
    }
    await convert_url_images_to_base64(form, user=user)
    note = '[Image unavailable: it was deleted or cannot be read]'
    content = form['messages'][0]['content']
    assert content[1]['image_url']['url'].startswith('data:image/png;base64,')
    assert content[2] == {'type': 'text', 'text': note}
    # A web link the server cannot fetch is left for the provider to fetch.
    assert content[3] == {'type': 'image_url', 'image_url': {'url': 'https://images.test.invalid/cat.png'}}
    assert form['messages'][1]['content'][1] == {'type': 'input_text', 'text': note}
