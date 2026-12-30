import time
from zoneinfo import ZoneInfo

import pytest
from open_webui.internal.db import get_async_db
from open_webui.models.team import ModelPrice, QuotaEntry, QuotaUsageHourly
from open_webui.utils import quota_usage, quotas
from sqlalchemy import select
from test_quotas import setup


def test_tokens_are_normalized_across_providers():
    openai = quota_usage.usage_tokens(
        {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 60}}
    )
    assert openai == {
        'prompt_tokens': 100,
        'completion_tokens': 20,
        'cache_read_tokens': 60,
        'cache_write_tokens': 0,
        'total_tokens': 120,
    }
    # Anthropic reports cache reads and writes outside input_tokens.
    claude = quota_usage.usage_tokens(
        {'input_tokens': 10, 'output_tokens': 5, 'cache_read_input_tokens': 30, 'cache_creation_input_tokens': 7},
        'anthropic',
    )
    assert claude['prompt_tokens'] == 47 and claude['total_tokens'] == 52 and claude['cache_write_tokens'] == 7
    assert quota_usage.usage_tokens(None)['total_tokens'] == 0
    assert quota_usage.usage_tokens({'prompt_tokens': 'bad'})['total_tokens'] == 0


async def price(model_id, expression):
    async with get_async_db() as db:
        db.add(ModelPrice(model_id=model_id, expression=expression, multiplier='1', revision=1, updated_at=0))
        await db.commit()


async def send(user_id, model_id, usage):
    entry = await quotas.reserve(user_id, model_id, {'prompt_tokens': 1, 'completion_tokens': 1})
    await quotas.mark_sent(entry)
    await quotas.settle(entry, usage)
    return entry


@pytest.mark.asyncio
async def test_settled_requests_feed_the_log_and_the_hourly_rollup():
    await setup(10**9, 'credits')
    await price('model', 'p * 2 + c * 8')  # USD per million tokens
    first = await send('alice', 'model', {'prompt_tokens': 1000, 'completion_tokens': 500})
    await send('alice', 'model', {'prompt_tokens': 1000, 'completion_tokens': 500})
    unsent = await quotas.reserve('alice', 'model', {})
    await quotas.settle(unsent)  # never sent: released, not counted
    async with get_async_db() as db:
        row = await db.get(QuotaEntry, first['id'])
        assert (row.prompt_tokens, row.completion_tokens, row.total_tokens) == (1000, 500, 1500)
        assert row.cost == row.charged == 6000  # (1000*2 + 500*8) / 1e6 USD = 0.006 USD
        [hour] = (await db.execute(select(QuotaUsageHourly))).scalars().all()
    assert (hour.requests, hour.total_tokens, hour.cost) == (2, 3000, 12000)
    assert hour.hour == row.created_at // 3600 * 3600

    async with get_async_db() as db:
        rows = await quota_usage.hourly_rows(db, 0, int(time.time()) + 3600)
    stats = quota_usage.statistics(rows, tz_offset_minutes=480, by_user=True)
    assert stats['summary']['requests'] == 2 and stats['models'][0]['model_id'] == 'model'
    assert stats['users'][0]['user_id'] == 'alice' and len(stats['series']) == 1


@pytest.mark.asyncio
async def test_request_count_plans_still_show_what_requests_cost():
    await setup(100, 'requests')
    await price('priced', 'p * 2 + c * 8')
    priced = await send('bob', 'priced', {'prompt_tokens': 1000, 'completion_tokens': 500})
    free = await send('bob', 'unpriced', {'prompt_tokens': 10, 'completion_tokens': 5})
    async with get_async_db() as db:
        priced_row, free_row = await db.get(QuotaEntry, priced['id']), await db.get(QuotaEntry, free['id'])
    assert priced_row.charged == 1 and priced_row.cost == 6000
    assert free_row.charged == 1 and free_row.cost == 0 and free_row.total_tokens == 15
    summary = await quotas.quota_summary('bob')
    assert summary['period']['used'] == 2


def test_monthly_report_matches_the_reference_layout():
    zone = ZoneInfo('Asia/Shanghai')
    start = int(quota_usage.month_bounds('2026-10', zone)[0].timestamp())

    def row(user, model, hour, cost, tokens, requests=1):
        values = dict.fromkeys(quota_usage.SUM_FIELDS, 0)
        values.update(requests=requests, total_tokens=tokens, cost=cost)
        return QuotaUsageHourly(user_id=user, model_id=model, hour=hour, **values)

    rows = [
        row('a', 'gpt-big', start, 5_000_000, 1000, 3),
        row('a', 'gpt-small', start + 86400, 1_250_000, 4000),
        row('b', 'gpt-big', start + 2 * 86400, 2_000_000, 900, 2),
        row('gone', 'gpt-big', start, 10_000, 10),  # deleted account
    ]
    users = [('a', 'alice', 'acme'), ('b', 'bob', 'acme、beta'), ('c', 'carol', None)]
    report = quota_usage.render_monthly_report('Team', '2026-10', zone, rows, users, now=start)
    assert report.startswith('# Team 2026-10 使用记录月报')
    assert '- 统计周期：2026-10-01 00:00:00 至 2026-11-01 00:00:00（Asia/Shanghai）' in report
    assert '- 统计用户数：4' in report and '- 总花销：8.26 USD' in report and '- 请求数：7' in report
    assert '| 排名 | 用户 | 企业 ID | 总花销（USD） | 总 token 消耗 | 请求数 |' in report
    assert '| 1 | alice | acme | 6.25 | 5,000 | 4 |' in report
    assert '| 2 | bob | acme、beta | 2.00 | 900 | 2 |' in report
    assert '| 3 | gone | — | 0.01 | 10 | 1 |' in report  # deleted account
    assert '| 4 | carol | 本地账号 | 0.00 | 0 | 0 |' in report  # zero-usage users are listed last
    assert '- 企业 ID：acme' in report and '邮箱' not in report
    alice = report.split('### alice 的使用报告')[1].split('\n### ')[0]
    assert alice.index('| gpt-big | 5.00 |') < alice.index('| gpt-small | 1.25 |')
    assert '| 2026-10-01 | 5.00 | 1,000 |' in report
    carol = report.split('### carol 的使用报告')[1]
    assert '无模型统计数据。' in carol and '无按日统计数据。' in carol


@pytest.mark.asyncio
async def test_members_are_identified_by_enterprise_connect_id():
    from open_webui.models.team import EnterpriseIdentity
    from open_webui.routers import team

    async with get_async_db() as db:
        for index, (connection, user_id) in enumerate([('acme', 'u1'), ('beta', 'u1'), ('acme', 'u2')]):
            db.add(
                EnterpriseIdentity(
                    id=str(index),
                    connection_id=connection,
                    tenant_id='t',
                    subject=str(index),
                    user_id=user_id,
                    profile={},
                )
            )
        await db.commit()
        assert await team._orgs(db, ['u1', 'u2', 'local']) == {'u1': 'acme、beta', 'u2': 'acme'}
        assert await team._orgs(db, []) == {}


def billing_row(user, hour, cost, model='gpt'):
    values = dict.fromkeys(quota_usage.SUM_FIELDS, 0)
    values.update(requests=1, cost=cost)
    return QuotaUsageHourly(user_id=user, model_id=model, hour=hour, **values)


def test_monthly_billing_is_sparse_ordered_and_exact():
    zone = ZoneInfo('Asia/Singapore')
    start = int(quota_usage.month_bounds('2026-12', zone)[0].timestamp())  # 2026-11-30 16:00 UTC
    day = 86400
    rows = [
        billing_row('b', start + 2 * day, 100_000),
        billing_row('b', start + 2 * day + 3600, 200_000, 'other'),  # same day, another model
        billing_row('a', start, 12_345_000),  # first hour of the month in Singapore
        billing_row('a', start + 2 * day, 76_778_450),
        billing_row('c', start + 3 * day, 0),  # free model: never listed
        billing_row('gone', start + 28 * day, 300_000),  # deleted account
        billing_row('a', start - 3600, 9_000_000),  # last hour of November in Singapore
        billing_row('d', start + 9 * day, 300_000),  # ties with 'gone' and 'b'
    ]
    users = {
        'a': {'username': 'alice', 'email': 'alice@company.com', 'name': 'Alice', 'enterprise_ids': ['acme']},
        'b': {'username': '', 'email': '', 'name': 'Bob', 'enterprise_ids': []},
        'd': {'username': 'dan', 'email': 'dan@company.com', 'name': 'Dan', 'enterprise_ids': []},
    }
    data = quota_usage.monthly_billing('2026-12', zone, rows, users)
    assert (data['month'], data['currency'], data['start_date'], data['end_date']) == (
        '2026-12',
        'USD',
        '2026-12-01',
        '2026-12-29',
    )
    assert [user['user_id'] for user in data['users']] == ['a', 'b', 'd', 'gone']  # cost, then ID
    alice, bob, _, gone = data['users']
    assert alice == {
        'user_id': 'a',
        'username': 'alice',
        'email': 'alice@company.com',
        'name': 'Alice',
        'enterprise_ids': ['acme'],
        'total_cost': 89.12345,
        'daily': [{'date': '2026-12-01', 'cost': 12.345}, {'date': '2026-12-03', 'cost': 76.77845}],
    }
    assert bob['daily'] == [{'date': '2026-12-03', 'cost': 0.3}] and bob['total_cost'] == 0.3  # not 0.30000000000000004
    assert gone == {
        'user_id': 'gone',
        'username': '',
        'email': '',
        'name': '',
        'enterprise_ids': [],
        'total_cost': 0.3,
        'daily': [{'date': '2026-12-29', 'cost': 0.3}],
    }
    assert data['total_cost'] == 90.02345
    assert isinstance(
        quota_usage.monthly_billing('2026-12', zone, [billing_row('a', start, 20_000_000)], {})['total_cost'], int
    )
    assert quota_usage.monthly_billing('2026-01', zone, [], {}) == {
        'month': '2026-01',
        'currency': 'USD',
        'start_date': '',
        'end_date': '',
        'total_cost': 0,
        'users': [],
    }


def billing_request(**headers):
    from fastapi import Request

    raw = [(name.replace('_', '-').encode(), value.encode()) for name, value in headers.items()]
    return Request({'type': 'http', 'method': 'GET', 'path': '/', 'headers': raw, 'query_string': b''})


async def call_billing(month, user=None, *, auth_token=None, **headers):
    import json

    from fastapi import BackgroundTasks, Response
    from open_webui.routers import team

    result = await team.admin_monthly_billing(
        billing_request(**headers), Response(), BackgroundTasks(), month, auth_token=auth_token
    )
    if isinstance(result, dict):
        return 200, result
    return result.status_code, json.loads(result.body)


@pytest.mark.asyncio
async def test_monthly_billing_api_answers_admins_and_its_own_key(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials
    from open_webui.models.users import User
    from open_webui.routers import team

    key = 'b' * 64
    monkeypatch.setattr(team, 'TEAM_BILLING_API_KEY', key)
    signed_out = AsyncMock(side_effect=HTTPException(401, 'Not authenticated'))
    monkeypatch.setattr(team, 'get_current_user', signed_out)

    # Wrong or missing credentials fall through to the normal sign-in, which refuses them.
    assert await call_billing('2026-12') == (
        401,
        {'code': 401, 'message': 'Not authenticated', 'reason': 'UNAUTHORIZED'},
    )
    assert (await call_billing('2026-12', x_api_key='b' * 63))[0] == 401
    monkeypatch.setattr(team, 'get_current_user', AsyncMock(return_value=SimpleNamespace(id='m', role='user')))
    status, body = await call_billing('2026-12')
    assert status == 403 and body['reason'] == 'FORBIDDEN'

    # The billing key works in x-api-key or as a bearer token, without a signed-in user.
    monkeypatch.setattr(team, 'get_current_user', signed_out)
    assert (await call_billing('2026-12', x_api_key=key))[0] == 200
    bearer = HTTPAuthorizationCredentials(scheme='Bearer', credentials=key)
    assert (await call_billing('2026-12', auth_token=bearer))[0] == 200
    monkeypatch.setattr(team, 'TEAM_BILLING_API_KEY', '')  # unset: no key matches
    assert (await call_billing('2026-12', x_api_key=key))[0] == 401

    monkeypatch.setattr(team, 'get_current_user', AsyncMock(return_value=SimpleNamespace(id='admin', role='admin')))
    assert await call_billing(None) == (400, {'code': 400, 'message': 'month is required, use YYYY-MM'})
    for month in ('2026-1', '2026-13', '2026-00', '2026-12-01', '2026-12\n', '26-12'):
        assert await call_billing(month) == (
            400,
            {'code': 400, 'message': 'Invalid month format, use YYYY-MM', 'reason': 'INVALID_MONTH'},
        )

    zone = ZoneInfo('Asia/Singapore')
    start = int(quota_usage.month_bounds('2026-12', zone)[0].timestamp())
    async with get_async_db() as db:
        for identifier, email, info in (
            ('local', 'local@company.com', None),
            ('sso', 'sso@sso.identity.invalid', {'enterprise_email': 'sso@company.com'}),
            ('sso-private', 'private@sso.identity.invalid', {}),
        ):
            db.add(
                User(
                    id=identifier,
                    name=identifier.title(),
                    username=identifier,
                    email=email,
                    info=info,
                    role='user',
                    last_active_at=0,
                    created_at=0,
                    updated_at=0,
                )
            )
        db.add(billing_row('local', start, 1_000_000))
        db.add(billing_row('sso', start + 86400, 2_000_000))
        db.add(billing_row('sso-private', start + 86400, 500_000))
        db.add(billing_row('local', start + 31 * 86400, 7_000_000))  # January
        await db.commit()
    status, body = await call_billing('2026-12')
    assert status == 200 and body['code'] == 0 and body['message'] == 'success'
    data = body['data']
    assert data['total_cost'] == 3.5 and (data['start_date'], data['end_date']) == ('2026-12-01', '2026-12-02')
    assert [(user['user_id'], user['email'], user['username']) for user in data['users']] == [
        ('sso', 'sso@company.com', 'sso'),
        ('local', 'local@company.com', 'local'),
        ('sso-private', '', 'sso-private'),  # an internal sign-in address is not an email
    ]
