import time

from fastapi import HTTPException
from open_webui.models.auth_sessions import session_deadline
from open_webui.models.auths import Auths
from open_webui.utils.auth import create_token, decode_token, is_verified_user


def create_browser_token(
    server_id,
    user_id,
    instance_user_id,
    chat_id,
    session,
    headers=None,
    cookies=None,
    *,
    resource='browser',
    session_stamp: str | None,
    sid: str | None,
):
    from open_webui.utils.oauth import encrypt_data

    relay = encrypt_data(
        {
            'authorization': (headers or {}).get('Authorization'),
            'cookies': cookies or {},
        }
    )
    return create_token(
        {
            'typ': 'browser_view',
            'server': server_id,
            'user': user_id,
            'session_stamp': session_stamp,
            'sid': sid,
            'instance_user': instance_user_id,
            'chat': chat_id,
            'session': session['id'],
            'resource': resource,
            'model': (headers or {}).get('X-Machine-Model-Id'),
            'capability': session['token'],
            'relay': relay,
        },
    )


async def browser_access(server_id, sid, browser_token, request=None):
    data = decode_token(browser_token)
    if not data or data.get('typ') != 'browser_view' or data.get('server') != server_id or data.get('session') != sid:
        raise HTTPException(401, 'Browser session expired')
    auth, user, session = await Auths.get_auth_user_session(data.get('user') or '', data.get('sid'))
    if (
        auth is None
        or not is_verified_user(user)
        or data.get('session_stamp') != auth.session_stamp
        or (data.get('sid') and (session is None or session_deadline(session) <= int(time.time())))
    ):
        raise HTTPException(401, 'Browser session expired')
    if server_id == 'managed':
        from open_webui.utils.auth import get_optional_verified_user_from_request
        from open_webui.utils.sandboxes import workspace_scope
        from fastapi import Request, WebSocket

        if isinstance(request, WebSocket):
            request = Request({**request.scope, 'type': 'http', 'method': 'GET'})
        current = await get_optional_verified_user_from_request(request) if request is not None else None
        if current is None or current.id != user.id:
            raise HTTPException(403, 'Open this browser in its owner session')
        await workspace_scope(current, {'chat_id': data.get('chat', '')})
    from open_webui.utils.oauth import decrypt_data

    data['relay'] = decrypt_data(data['relay'])
    return user, data
