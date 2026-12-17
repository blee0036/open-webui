"""On-demand start and resource limits; no Docker required."""

import asyncio
import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

docker = pytest.importorskip('docker')
from starlette.requests import Request  # noqa: E402


def controller(monkeypatch, **env):
    monkeypatch.setenv('SANDBOX_STATE_DIR', tempfile.mkdtemp())
    monkeypatch.setenv('SANDBOX_CONTROLLER_KEY', 'test-key')
    for key in ('SANDBOX_MEMORY', 'SANDBOX_SWAP', 'SANDBOX_CPUS', 'SANDBOX_AGENT_WAIT_SECONDS'):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    path = Path(__file__).parents[1] / 'controller.py'
    spec = importlib.util.spec_from_file_location('team_test_on_demand_' + str(sorted(env.items())), path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def request(method='GET', query=''):
    return Request({'type': 'http', 'method': method, 'path': '/', 'query_string': query.encode(), 'headers': []})


def answer(module, row, path, query=''):
    key = module.probe_key(path, request(query=query))
    assert key is not None, path
    response = module.stopped_answer(row, key)
    return response and (response.status_code, json.loads(response.body))


def test_probes_of_a_never_started_workspace_do_not_start_it(monkeypatch):
    module = controller(monkeypatch)
    row = module.get_workspace('u1', 'personal')
    assert answer(module, row, 'skills') == (200, [])
    assert answer(module, row, 'files/cwd')[1]['home'] == '/home/user'
    assert answer(module, row, 'files/read', 'path=%2Fhome%2Fuser%2FAGENTS.md')[0] == 404
    assert answer(module, row, 'ports') == (200, {'ports': []})
    assert answer(module, row, 'api/terminals') == (200, [])
    # The tool spec is learned from the first runtime of this image, which has to start once.
    assert answer(module, row, 'openapi.json') is None


def test_cached_answers_are_served_while_stopped(monkeypatch):
    module = controller(monkeypatch)
    row = module.get_workspace('u1', 'personal')
    other = module.get_workspace('u2', 'personal')
    module.cache_put(module.IMAGE_SCOPE, 'openapi.json', 200, b'{"paths": {}}')
    module.cache_put(row['id'], 'skills', 200, b'[{"name": "mine"}]')
    agents = 'files/read?path=%2Fhome%2Fuser%2FAGENTS.md'
    module.cache_put(row['id'], agents, 200, b'{"content": "rules"}')

    assert answer(module, other, 'openapi.json') == (200, {'paths': {}})  # Image-wide.
    assert answer(module, row, 'skills') == (200, [{'name': 'mine'}])
    assert answer(module, other, 'skills') == (200, [])  # Never shared between workspaces.
    assert answer(module, row, 'files/read', agents.split('?', 1)[1]) == (200, {'content': 'rules'})

    module.forget_workspace_probes(row['id'])
    assert answer(module, row, 'skills') == (200, [])


def test_real_work_still_starts_the_runtime(monkeypatch):
    module = controller(monkeypatch)
    assert module.probe_key('execute', request('POST')) is None
    assert module.probe_key('files/list', request(query='directory=%2F')) is None
    assert module.probe_key('files/read', request(query='path=%2Fhome%2Fuser%2Fdata.csv')) is None
    assert module.probe_key('skills/read', request(query='name=x')) is None
    assert module.probe_key('files/cwd', request('POST')) is None


def test_memory_swap_and_cpu_settings(monkeypatch):
    default = controller(monkeypatch)
    assert (default.MEMORY, default.SWAP, default.CPUS) == (2 * 1024**3, 0, 1.0)
    module = controller(monkeypatch, SANDBOX_MEMORY='4g', SANDBOX_SWAP='8G', SANDBOX_CPUS='2')
    assert (module.MEMORY, module.SWAP, module.CPUS) == (4 * 1024**3, 8 * 1024**3, 2.0)
    assert module.parse_bytes('512m') == 512 * 1024**2
    assert module.parse_bytes('1.5Gi') == int(1.5 * 1024**3)
    with pytest.raises(RuntimeError):
        controller(monkeypatch, SANDBOX_MEMORY='64m')


def test_agent_commands_never_wait_without_bound(monkeypatch):
    module = controller(monkeypatch, SANDBOX_AGENT_WAIT_SECONDS='0.05')
    row = module.get_workspace('u1', 'personal')

    async def enter():
        async with module.agent_execution(row):
            return 'ran'

    async def scenario():
        assert await enter() == 'ran'
        # Manual control answers at once instead of waiting for someone to resume the queue.
        module.manual.add(row['id'])
        with pytest.raises(module.Busy, match='manual control'):
            await enter()
        module.manual.discard(row['id'])
        # A previous command still holding the workspace bounds the wait.
        async with module.locks[row['id']]:
            with pytest.raises(module.Busy, match='still running'):
                await enter()
        assert module.agent_waiters[row['id']] == 0
        # A full controller bounds the queue wait and leaves the workspace stopped, not queued.
        module.active.update(f'other-{i}' for i in range(module.MAX_RUNNING))
        with pytest.raises(module.Busy, match='sandboxes are in use'):
            await module.ensure(row, 0.05)
        assert module.queue == [] and module.get_workspace('u1', 'personal')['status'] == 'stopped'

    asyncio.run(scenario())


def test_long_commands_are_polled_within_the_runtime_wait_limit(monkeypatch):
    module = controller(monkeypatch)
    assert module.TIMEOUT == 1800
    waits = []

    class Response:
        def __init__(self, body):
            self.status, self.body = 200, body

        async def json(self):
            return self.body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            return False

    class Session:
        def post(self, url, **kwargs):
            return Response({'id': 'p1', 'status': 'running'})

        def get(self, url, params, **kwargs):
            waits.append(float(params['wait']))
            return Response({'id': 'p1', 'status': 'running' if len(waits) < 3 else 'done', 'exit_code': 0})

    row = module.get_workspace('u1', 'personal')
    result, code = asyncio.run(module.run_agent_command(row, Session(), 'http://runtime', {}, {'command': 'x'}))
    assert code == 200 and result['status'] == 'done'
    assert waits == [300, 300, 300]  # open-terminal rejects wait > 300


def test_terminal_takeover_ends_when_the_last_terminal_closes(monkeypatch):
    module = controller(monkeypatch)
    row = module.get_workspace('u1', 'personal')
    identifier = row['id']

    async def scenario():
        # Opening terminals pauses Agent commands only while one is still connected.
        await module.hold_manual_control(row)
        await module.hold_manual_control(row)
        module.drop_manual_control(identifier)
        assert identifier in module.manual
        module.drop_manual_control(identifier)
        assert identifier not in module.manual and module.resume_event(identifier).is_set()
        # An explicit takeover outlives its terminals until the user resumes.
        await module.control('u1', 'personal', module.Control(action='pause'))
        await module.hold_manual_control(row)
        module.drop_manual_control(identifier)
        assert identifier in module.manual
        await module.control('u1', 'personal', module.Control(action='resume'))
        assert identifier not in module.manual and identifier not in module.pinned

    asyncio.run(scenario())


class FakeDocker:
    """The Docker calls that stopping and startup cleanup make, recorded in order."""

    def __init__(self, module, containers=(), networks=()):
        self.calls, self.label = [], dict(module.LABEL)
        self.items = {name: self.container(name, status) for name, status in containers}
        self.nets = {name: self.network(name) for name in networks}
        self.containers = SimpleNamespace(get=self.get, list=self.list)
        self.networks = SimpleNamespace(get=self.get_network, list=lambda filters=None: list(self.nets.values()))

    def container(self, name, status):
        calls = self.calls
        return SimpleNamespace(
            name=name,
            status=status,
            labels=self.label,
            stop=lambda timeout: calls.append(('stop', name)),
            remove=lambda: calls.append(('remove', name)),
        )

    def network(self, name, subnet=None):
        calls, label = self.calls, self.label
        network = SimpleNamespace(name=name, attrs={'Labels': label, 'IPAM': {'Config': [{'Subnet': subnet}]}})

        def reload():
            network.attrs = {'Labels': label, 'Containers': {'controller': {}, 'egress': {}}}

        network.reload = reload
        network.disconnect = lambda container, force: calls.append(('disconnect', name, container))
        network.remove = lambda: calls.append(('remove network', name))
        return network

    def get(self, name):
        if name not in self.items:
            raise docker.errors.NotFound(name)
        return self.items[name]

    def list(self, all=False, filters=None):
        return [item for item in self.items.values() if all or item.status == 'running']

    def get_network(self, name):
        if name not in self.nets:
            raise docker.errors.NotFound(name)
        return self.nets[name]

    def close(self):
        pass


def test_a_stopped_workspace_gives_its_network_back(monkeypatch):
    """Docker's default pools hold about 30 networks, so only running workspaces keep one."""
    module = controller(monkeypatch)
    row = module.get_workspace('u1', 'project-1')
    name = module.name(row)
    api = FakeDocker(module, containers=[(name, 'running')], networks=[name])
    monkeypatch.setattr(module.docker, 'from_env', lambda timeout: api)

    module.stop_runtime(row)
    assert api.calls == [
        ('stop', name),
        ('remove', name),
        ('disconnect', name, 'controller'),
        ('disconnect', name, 'egress'),
        ('remove network', name),
    ]

    # A workspace that never got its network (its start failed) stops without error.
    other = module.get_workspace('u1', 'project-2')
    api.calls.clear()
    module.stop_runtime(other)
    assert api.calls == []


def test_startup_removes_runtimes_and_the_networks_earlier_versions_kept(monkeypatch):
    module = controller(monkeypatch)
    prefix = module.NAMESPACE + '-ws-'
    api = FakeDocker(
        module,
        containers=[(prefix + 'a', 'running'), (prefix + 'b', 'exited')],
        networks=[prefix + 'a', prefix + 'b', prefix + 'old', module.NAMESPACE + '-other'],
    )
    monkeypatch.setattr(module.docker, 'from_env', lambda timeout: api)

    async def start():
        async with module.lifespan(module.app):
            pass

    asyncio.run(start())
    assert [call for call in api.calls if call[0] == 'remove'] == [('remove', prefix + 'a'), ('remove', prefix + 'b')]
    removed = [call[1] for call in api.calls if call[0] == 'remove network']
    assert removed == [prefix + 'a', prefix + 'b', prefix + 'old']  # Not another network with the label.


def test_each_workspace_network_gets_a_free_subnet_of_its_own(monkeypatch):
    """Docker's default pools hold about 30 networks; the controller's range holds 4096."""
    module = controller(monkeypatch)
    row = module.get_workspace('u1', 'project-1')
    api = FakeDocker(module)
    for name, subnet in (
        ('owui-ws-a', '10.213.0.0/28'),
        ('owui-ws-b', '10.213.0.16/28'),
        ('someone-else', '10.213.0.32/27'),  # Any network on the host, not only ours.
        ('bridge', '172.17.0.0/16'),
        ('v6', 'fd00::/64'),
    ):
        api.nets[name] = api.network(name, subnet)
    created = []

    def create(name, **kwargs):
        created.append((name, kwargs['ipam']['Config'][0]['Subnet'], kwargs['internal']))
        raise RuntimeError('stop here')

    api.networks.create = create
    monkeypatch.setattr(module.docker, 'from_env', lambda timeout: api)
    with pytest.raises(RuntimeError, match='stop here'):
        module.start_runtime(row)
    assert created == [(module.name(row), '10.213.0.64/28', True)]


def test_a_full_subnet_range_and_a_bad_one_are_explained(monkeypatch):
    module = controller(monkeypatch, SANDBOX_SUBNET_POOL='10.9.0.0/27')
    api = FakeDocker(module)
    api.nets['x'] = api.network('x', '10.9.0.0/27')
    monkeypatch.setattr(module.docker, 'from_env', lambda timeout: api)
    with pytest.raises(RuntimeError, match=r'SANDBOX_SUBNET_POOL \(10.9.0.0/27\) is in use'):
        module.start_runtime(module.get_workspace('u1', 'project-1'))
    for value in ('10.9.0.0/29', '10.9.0.1/16', 'fd00::/64', 'nonsense'):
        with pytest.raises(RuntimeError, match='SANDBOX_SUBNET_POOL must be'):
            controller(monkeypatch, SANDBOX_SUBNET_POOL=value)
