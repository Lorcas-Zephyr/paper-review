"""Failed model calls must remain service failures, never paper findings."""

import io
from contextlib import redirect_stdout

import httpx
import pytest
from fastapi import HTTPException
from openai import OpenAI
from fastapi.testclient import TestClient

from audit_experiment import group6_api_server as service
from audit_experiment.group6_api_server import ExperimentDataAgent


def make_agent(handler):
    agent = ExperimentDataAgent(api_key='test-only-key', base_url='https://provider.invalid')
    agent.client.close()
    agent.client = OpenAI(
        api_key='test-only-key', base_url='https://provider.invalid', max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return agent


def test_auth_failure_is_sanitized_and_does_not_crash_on_gbk_stdout():
    agent = make_agent(lambda request: httpx.Response(401, request=request, json={
        'error': {'message': 'secret-provider-detail', 'type': 'authentication_error'},
    }))
    output = io.TextIOWrapper(io.BytesIO(), encoding='gbk', errors='strict')
    try:
        with redirect_stdout(output), pytest.raises(HTTPException) as caught:
            agent.run_full_audit('论文原文', enable_rules=False)
        assert caught.value.status_code == 502
        assert '认证失败' in caught.value.detail
        assert 'DEEPSEEK_API_KEY' in caught.value.detail
        assert 'secret-provider-detail' not in caught.value.detail
        output.flush()
    finally:
        agent.client.close()
        output.close()


def test_unconfigured_client_does_not_fabricate_a_critical_paper_issue():
    agent = ExperimentDataAgent(api_key='test-only-key')
    agent.client.close()
    agent.client = None
    with pytest.raises(HTTPException) as caught:
        agent.run_full_audit('论文原文', enable_rules=False)
    assert caught.value.status_code == 503


def test_provider_auth_failure_is_unhealthy_without_exposing_raw_error():
    agent = make_agent(lambda request: httpx.Response(401, request=request, json={
        'error': {'message': 'secret-provider-detail', 'type': 'authentication_error'},
    }))
    try:
        result = agent.health_check()
        assert result['status'] == 'unhealthy'
        assert '认证失败' in result['error']
        assert 'secret-provider-detail' not in result['error']
    finally:
        agent.client.close()


def test_successful_model_response_keeps_the_real_audit_contract():
    def handler(request):
        return httpx.Response(200, request=request, json={
            'id': 'test-completion', 'object': 'chat.completion', 'created': 1,
            'model': 'test-model', 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': '{"group_id":6,"audit_results":[{"id":"item-001","point":"误差报告","score":75,"level":"Warning","description":"缺少标准差","evidence_quote":"准确率为92%","suggestion":"补充重复实验的标准差"}]}',
            }}],
        })
    agent = make_agent(handler)
    try:
        result = agent.run_full_audit('准确率为92%', enable_rules=False)
        assert len(result.audit_results) == 1
        assert result.audit_results[0].score == 75
        assert result.audit_results[0].evidence_quote == '准确率为92%'
    finally:
        agent.client.close()


def test_failed_audit_does_not_replace_cached_or_saved_report(monkeypatch, tmp_path):
    agent = make_agent(lambda request: httpx.Response(401, request=request, json={
        'error': {'message': 'secret-provider-detail', 'type': 'authentication_error'},
    }))
    previous_result = service.AuditResponse(group_id=6, audit_results=[])
    result_file = tmp_path / 'audit_result.json'
    result_file.write_text('{"previous_report":true}', encoding='utf-8')
    monkeypatch.setattr(service, 'global_agent', agent)
    monkeypatch.setattr(service, 'latest_audit_result', previous_result)
    monkeypatch.setattr(service, 'RESULT_FILE', result_file)
    monkeypatch.setattr(service.expert_db, 'fetch_expert_knowledge', lambda: '')
    monkeypatch.setattr(service.expert_db, 'fetch_structured_rules', lambda: [])
    try:
        with TestClient(service.app) as client:
            response = client.post('/audit', json={
                'paper_id': 'failure-regression', 'content': '论文原文', 'enable_rules': False,
            })
        assert response.status_code == 502
        assert '认证失败' in response.json()['detail']
        assert service.latest_audit_result is previous_result
        assert result_file.read_text(encoding='utf-8') == '{"previous_report":true}'
        assert 'secret-provider-detail' not in response.text
    finally:
        agent.client.close()
