"""会话事务回滚、预算解析、模型异常处理与并发退款的边界测试。"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import io
import json

from fastapi.testclient import TestClient
import pytest

from app.demo import make_demo_runtime
from app.llm import chat
from app.llm.chat import ChatModel, ModelError
from app.llm.embeddings import EmbeddingError, normalize_vectors
from app.main import create_app
from app.retrieval.hybrid import HybridRetriever
from app.storage import serialize_session_state
from app.core.refund import request_refund, confirm_refund
from app.core.state import SessionState
from app.tools.orders import load_orders, check_refund_eligibility
from test_hybrid import DOCUMENTS
from test_storage_and_stream import make_runtime, parse_sse


def start(client):
    token = client.post('/api/sessions', json={'user_id': 'U01'}).json()['session_token']
    return token, {'Authorization': f'Bearer {token}'}


def snapshot(session):
    return (serialize_session_state(session.agent.state), deepcopy(session.agent.messages),
            deepcopy(session.history))


@pytest.mark.parametrize('path', ['/api/chat', '/api/chat/stream', '/api/session/reset'])
@pytest.mark.parametrize('failure', ['storage', 'processing', 'model'])
def test_failed_turn_restores_complete_session(tmp_path, monkeypatch, path, failure):
    runtime = make_runtime(tmp_path / 'rollback.db')
    try:
        with TestClient(create_app(runtime), raise_server_exceptions=False) as client:
            token, auth = start(client)
            for message in ['找手机', '申请退款']:
                assert client.post('/api/chat', headers=auth, json={'message': message}).status_code == 200
            session = runtime.get_session(token)
            before, saved = snapshot(session), runtime.store.load_session(token)
            if failure == 'storage':
                runtime.store._conn.execute("""CREATE TRIGGER fail_session BEFORE INSERT ON sessions
                    BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
            elif path.endswith('reset'):
                original = session.agent.reset
                def broken_reset():
                    original()
                    raise RuntimeError('reset failed')
                monkeypatch.setattr(session.agent, 'reset', broken_reset)
            else:
                original = session.agent.model.complete
                def broken_model(messages, tools):
                    if messages[-1]['role'] == 'tool':
                        raise ModelError('model failed') if failure == 'model' else RuntimeError('processing failed')
                    return original(messages, tools)
                monkeypatch.setattr(session.agent.model, 'complete', broken_model)
            response = client.post(path, headers=auth, json={} if path.endswith('reset') else {'message': '找手机'})
            if path.endswith('stream'):
                events = parse_sse(response.text)
                assert events[-1][0] == 'error'
                assert all(kind != 'done' for kind, _ in events)
                if failure == 'storage':
                    assert '暂时无法保存对话' in events[-1][1]['reply']
            else:
                assert response.status_code == (503 if failure == 'storage' or failure == 'model' and not path.endswith('reset') else 500)
                if failure == 'storage':
                    assert '会话未更新' in response.json()['detail']
            assert snapshot(session) == before
            after = runtime.store.load_session(token)
            assert serialize_session_state(after['state']) == serialize_session_state(saved['state'])
            assert after['messages'] == saved['messages']
            assert after['history'] == saved['history']
            if failure == 'storage':
                runtime.store._conn.execute('DROP TRIGGER fail_session')
                retry = client.post(path, headers=auth, json={} if path.endswith('reset') else {'message': '找手机'})
                assert retry.status_code == 200
                if path.endswith('stream'):
                    assert parse_sse(retry.text)[-1][0] == 'done'
    finally:
        runtime.store.close()


@pytest.mark.parametrize('amount,expected', [('1,500', 1500), ('1.5万', 15000), ('2万', 20000)])
def test_demo_money_formats(amount, expected):
    runtime = make_demo_runtime()
    try:
        with TestClient(create_app(runtime)) as client:
            _, auth = start(client)
            result = client.post('/api/chat', headers=auth, json={'message': f'预算{amount}元，推荐手机'}).json()
            action = result['actions'][0]
            assert action['arguments']['budget'] == expected
            assert action['result']['actual_max_price'] == expected
            assert all(p['price'] <= expected for p in action['result']['recommendations'])
    finally:
        runtime.store.close()


@pytest.mark.parametrize('amount', ['0', '-1500', '1500.50', '1500.5', '1,50'])
def test_demo_invalid_budget_never_uses_profile(amount):
    runtime = make_demo_runtime()
    try:
        with TestClient(create_app(runtime)) as client:
            token, auth = start(client)
            client.post('/api/chat', headers=auth, json={'message': '预算6000元，推荐手机'})
            before = serialize_session_state(runtime.get_session(token).agent.state)
            result = client.post('/api/chat', headers=auth, json={'message': f'找{amount}元以内的手机'}).json()
            assert '正整数' in result['reply']
            assert not any(a['result'].get('recommendations') for a in result['actions'])
            assert serialize_session_state(runtime.get_session(token).agent.state) == before
    finally:
        runtime.store.close()


def test_reset_restores_initial_profile_and_explains_contract():
    runtime = make_demo_runtime()
    try:
        with TestClient(create_app(runtime)) as client:
            token, auth = start(client)
            client.post('/api/chat', headers=auth, json={'message': '预算6000元，推荐手机'})
            reply = client.post('/api/session/reset', headers=auth).json()['reply']
            assert '初始默认偏好' in reply
            session = runtime.get_session(token)
            assert session.agent.state.facts.get('budget') is None
            assert session.agent.state.facts.get('profile').value['phone']['max_price'] == 3000
            result = client.post('/api/chat', headers=auth, json={'message': '推荐手机'}).json()
            assert result['actions'][0]['result']['actual_max_price'] == 3000
    finally:
        runtime.store.close()


@pytest.mark.parametrize('field,value', [
    ('choice', None), ('choice', []), ('choice', 'text'), ('choice', 42),
    ('message', None), ('message', []), ('message', 'text'), ('message', 42),
    ('content', []), ('content', 42), ('tool_calls', 'text'), ('tool_calls', 42),
    ('tool_calls', False), ('tool_calls', {}), ('tool_calls', [None]),
    ('tool_calls', [{'id': 'a', 'function': 'invalid'}]),
])
def test_non_object_model_response_is_typed(monkeypatch, value, field):
    message = {'role': 'assistant', 'content': 'ok'}
    if field in ('content', 'tool_calls'):
        message[field] = value
    body = {'choices': [value if field == 'choice' else {'message': value if field == 'message' else message}]}
    monkeypatch.setattr(chat, 'urlopen', lambda *a, **k: io.BytesIO(json.dumps(body).encode()))
    with pytest.raises(ModelError):
        ChatModel(api_key='test').complete([], [])


@pytest.mark.parametrize('value', [10**1000, 10**200], ids=['overflow-on-finite', 'overflow-on-norm'])
@pytest.mark.parametrize('stage', ['index', 'query'])
def test_huge_embedding_is_typed_and_falls_back(value, stage):
    with pytest.raises(EmbeddingError):
        normalize_vectors([[value]], 1)
    class Huge:
        def embed(self, texts):
            if stage == 'query' and len(texts) == len(DOCUMENTS):
                return [[1] for _ in texts]
            return [[value] for _ in texts]
    result = HybridRetriever(DOCUMENTS, Huge()).search('保修')
    assert result['mode'] == 'bm25_only'
    assert result['hits'][0]['id'] == 'a'


@pytest.mark.parametrize('text,tool,ids', [
    ('查询 redmiNOTE13 详情', 'product_detail', ['P02']),
    ('查看 Reno 11 库存', 'product_detail', ['P01']),
    ('对比 reno11 和 Redmi Note 13', 'compare', ['P01', 'P02']),
    ('对比 Redmi Note 和 Reno 11', 'compare', ['P02', 'P01']),
])
def test_demo_recognizes_product_names(text, tool, ids):
    runtime = make_demo_runtime()
    try:
        with TestClient(create_app(runtime)) as client:
            _, auth = start(client)
            result = client.post('/api/chat', headers=auth, json={'message': text}).json()
            action = result['actions'][0]
            assert action['name'] == tool
            actual = action['arguments'].get('product_ids', [action['arguments'].get('product_id')])
            assert actual == ids
            assert '本轮未能核验' not in result['reply']
    finally:
        runtime.store.close()


def test_two_runtimes_accept_shared_order_only_once(tmp_path):
    runtimes = [make_runtime(tmp_path / 'shared.db') for _ in range(2)]
    try:
        clients = [TestClient(create_app(r)) for r in runtimes]
        auths = [start(c)[1] for c in clients]
        confirmations = [c.post('/api/chat', headers=a, json={'message': '申请退款'}).json()['confirmation_id']
                         for c, a in zip(clients, auths)]
        def confirm(i):
            return clients[i].post('/api/refunds/confirm', headers=auths[i], json={'confirmation_id': confirmations[i]})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(confirm, range(2)))
        assert sorted(r.status_code for r in results) == [200, 409]
        stored = runtimes[0].store.list_orders()[0]
        assert all(r.orders[0] == stored for r in runtimes)
        loser = next(i for i, r in enumerate(results) if r.status_code == 409)
        assert clients[loser].get('/api/session', headers=auths[loser]).json()['pending_refund'] is None
        saved = runtimes[loser].store.load_session(auths[loser]['Authorization'].split()[1])
        assert saved['state'].pending_refund is None
        assert saved['history'][-1]['kind'] == 'blocked'
        assert confirm(loser).status_code == 409
        assert runtimes[0].store.list_orders()[0] == stored
    finally:
        for runtime in runtimes:
            runtime.store.close()


@pytest.mark.parametrize('amount', [-1, 0, '2999', None, True, False, float('inf'), float('nan'),
                                    pytest.param(10**1000, id='overflow')])
def test_invalid_order_amount_rejected_on_request_and_confirmation(amount):
    from datetime import date
    today = date(2026, 11, 17)
    orders, state = load_orders(), SessionState()
    pending = request_refund(state, orders, 'U01', 'O01', today=today)
    orders[0]['amount'] = amount
    assert not check_refund_eligibility(orders, 'U01', 'O01', today=today)['eligible']
    assert confirm_refund(state, orders, 'U01', pending['confirmation_id'], today=today)['kind'] == 'blocked'
    assert request_refund(state, orders, 'U01', 'O01', today=today)['kind'] == 'blocked'
    assert orders[0]['status'] == 'delivered'


@pytest.mark.parametrize('amount', [1, 2999.5])
def test_positive_integer_and_float_amounts_remain_refundable(amount):
    from datetime import date
    today = date(2026, 11, 17)
    orders, state = load_orders(), SessionState()
    orders[0]['amount'] = amount
    pending = request_refund(state, orders, 'U01', 'O01', today=today)
    assert pending['kind'] == 'confirmation_required'
    assert confirm_refund(state, orders, 'U01', pending['confirmation_id'], today=today)['amount'] == amount


@pytest.mark.parametrize('value', [0, -1, -60, True, False, None, '60', float('nan'), float('inf')])
def test_invalid_rrf_k_rejected(value):
    with pytest.raises(ValueError):
        HybridRetriever(DOCUMENTS, None, rrf_k=value)
