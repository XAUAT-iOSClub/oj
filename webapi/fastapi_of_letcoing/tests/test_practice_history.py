"""练习数据：提交历史合并、个人进度、全站统计、收藏与代码草稿。"""
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from flask_restx import Api

from interfaces.service_interfaces import IJWTService, IRedisService
from models import db_models as m
from models.glot_models import CodeExecutionResponse
from services import practice_history as history
from test_job_reliability import worker
from test_review_regressions import fixture_problem

BASE = history.LIBRARY_ID_BASE
START = datetime(2026, 11, 1, 12, 0, 0)


class FakeJWT:
    """用「Bearer 用户ID」代替真实令牌，仅用于隔离控制器行为。"""

    def verify_access_token(self, token):
        return {'id': token, 'user_id': int(token), 'role': 'member'} if token.isdigit() else None


@contextmanager
def signed_in(cache):
    services = {IJWTService: FakeJWT(), IRedisService: cache}
    targets = ['middleware.auth_middleware', 'controllers.problem_controller', 'controllers.user_controller']
    patches = [patch(f'{target}.inject', side_effect=services.__getitem__) for target in targets]
    for item in patches:
        item.start()
    try:
        yield
    finally:
        for item in patches:
            item.stop()


@pytest.fixture
def client(app, db, cache):
    from controllers.favorite_controller import api as favorite_api
    from controllers.problem_controller import api as problem_api
    from controllers.submission_controller import api as submission_api
    from controllers.user_code_controller import api as code_api
    from controllers.user_controller import api as user_api
    rest = Api(app)
    rest.add_namespace(problem_api, path='/problems')
    rest.add_namespace(submission_api, path='/submissions')
    rest.add_namespace(favorite_api, path='/favorites')
    rest.add_namespace(user_api, path='/users')
    rest.add_namespace(code_api, path='/user')
    with signed_in(cache):
        yield app.test_client()


def auth(user):
    return {'Authorization': f'Bearer {user.id}'}


def regular(user, problem, status, minutes, language='cpp', **extra):
    return m.Submission.create(user=user, problem=problem, code='int main(){}', language=language,
        status=status, created_at=START + timedelta(minutes=minutes), **extra)


def library(user, problem, status, minutes, language='cpp', **extra):
    values = {'contest_eligible': False, **extra}
    return m.ContestSubmission.create(contest=problem.contest, contest_problem=problem, user=user,
        problem_index=problem.problem_index, code='print(1)', language=language, status=status,
        created_at=START + timedelta(minutes=minutes), job_id=uuid4().hex, **values)


@pytest.fixture
def practice(db):
    owner, contest, ended = fixture_problem()
    other = m.User.create(username='other')
    first = m.Problem.create(id=1001, title='A', description='A')
    second = m.Problem.create(id=1002, title='B', description='B')
    regular(owner, first, 'WA', 0)
    regular(owner, first, 'AC', 1)
    library(owner, ended, 'WA', 2, language='python')
    regular(owner, second, 'CE', 3)
    library(owner, ended, 'AC', 4)
    regular(owner, second, 'Running', 5)
    # 以下均不属于 owner 的练习历史
    regular(other, first, 'AC', 6)
    library(owner, ended, 'AC', 7, contest_eligible=True)
    library(owner, ended, 'AC', 8, rejudge_of=1)
    return owner, other, ended


def test_history_merges_sources_in_time_order_and_pages(client, practice):
    owner, _, ended = practice
    body = client.get('/submissions?per_page=50', headers=auth(owner)).json
    assert body['total'] == 6
    assert [(row['source'], row['status']) for row in body['data']] == [
        ('regular', 'Running'), ('library', 'AC'), ('regular', 'CE'),
        ('library', 'WA'), ('regular', 'AC'), ('regular', 'WA')]
    assert body['data'][1]['problem_id'] == BASE + ended.id
    assert body['data'][1]['problem_title'] == ended.title
    pages = [client.get(f'/submissions?per_page=4&page={n}', headers=auth(owner)).json for n in (1, 2)]
    assert [len(page['data']) for page in pages] == [4, 2]
    assert pages[0]['data'] + pages[1]['data'] == body['data']


def test_history_filters_apply_before_pagination(client, practice):
    owner, _, ended = practice

    def fetch(query):
        body = client.get(f'/submissions?per_page=1&{query}', headers=auth(owner)).json
        return body['total'], body['data'][0]['status'] if body['data'] else None

    assert fetch('status=AC') == (2, 'AC')
    assert fetch('status=judging') == (1, 'Running')
    assert fetch('language=python') == (1, 'WA')
    assert fetch('problem_id=1001') == (2, 'AC')
    assert fetch(f'problem_id={BASE + ended.id}') == (2, 'AC')
    assert fetch('status=TLE') == (0, None)
    for query in ('status=bogus', 'problem_id=-1', 'problem_id=abc', 'problem_id=0', 'language=' + 'x' * 51):
        assert client.get(f'/submissions?{query}', headers=auth(owner)).status_code == 400


def test_progress_and_profile_agree_and_stay_private(client, practice):
    owner, other, ended = practice
    assert client.get('/problems/progress').status_code == 401
    progress = client.get('/problems/progress', headers=auth(owner)).json['data']
    assert progress == {
        '1001': {'submissions': 2, 'accepted': 1},
        '1002': {'submissions': 2, 'accepted': 0},
        str(BASE + ended.id): {'submissions': 2, 'accepted': 1},
    }
    stats = client.get('/users/me/stats', headers=auth(owner)).json
    assert stats == {'solved': 2, 'submissions': 6, 'favorites': 0}
    assert client.get('/problems/progress', headers=auth(other)).json['data'] == {
        '1001': {'submissions': 1, 'accepted': 1}}


def test_catalog_stats_count_only_finished_practice_and_use_cache(client, practice, cache):
    owner, _, ended = practice
    m.Submission.create(user=owner, problem=1001, code='x', language='cpp', status='SystemError')
    body = client.get('/problems/stats').json['data']
    assert body == {
        '1001': {'submissions': 3, 'accepted': 2},
        '1002': {'submissions': 1, 'accepted': 0},
        str(BASE + ended.id): {'submissions': 2, 'accepted': 1},
    }
    regular(owner, 1001, 'AC', 20)
    assert client.get('/problems/stats').json['data'] == body
    cache._client.flushdb()
    assert client.get('/problems/stats').json['data']['1001'] == {'submissions': 4, 'accepted': 3}


def test_submission_detail_returns_own_code_and_compile_output(client, db, worker, practice):
    from pages.problem_data import PROBLEMS
    owner, other, ended = practice

    class Broken:
        async def execute_code(self, request):
            return CodeExecutionResponse('', "main.cpp:3: error: expected ';'", False, verdict='CE')

    worker.code_service = Broken()
    row = regular(owner, 1001, 'Pending', 30, job_id=uuid4().hex)
    with patch.dict(PROBLEMS, {1001: {'title': 'A', 'testCases': [{'input': 'secret', 'output': '1'}]}}):
        assert worker._process_task({'submission_id': row.id, 'job_id': row.job_id})
        detail = client.get(f'/submissions/{row.id}', headers=auth(owner)).json
    assert detail['status'] == 'CE' and detail['compile_error'] == "main.cpp:3: error: expected ';'"
    assert detail['code'] == 'int main(){}' and detail['source'] == 'regular'
    assert 'compile_output' not in detail['testcase_results'][0]
    assert client.get(f'/submissions/{row.id}', headers=auth(other)).status_code == 404

    failed = library(owner, ended, 'CE', 31, error_message='bad syntax', memory=4096)
    path = f'/problems/library/submission/{failed.id}'
    detail = client.get(path, headers=auth(owner)).json
    assert (detail['compile_error'], detail['code'], detail['memory_used']) == ('bad syntax', 'print(1)', 4)
    assert client.get(path, headers=auth(other)).status_code == 404


def test_runtime_stderr_is_not_persisted(db, worker, practice):
    from pages.problem_data import PROBLEMS
    owner, _, _ = practice

    class Crashing:
        async def execute_code(self, request):
            return CodeExecutionResponse('', f'got {request.stdin}', False, verdict='RE')

    worker.code_service = Crashing()
    row = regular(owner, 1001, 'Pending', 30, job_id=uuid4().hex)
    with patch.dict(PROBLEMS, {1001: {'testCases': [{'input': 'secret-input', 'output': '1'}]}}):
        assert worker._process_task({'submission_id': row.id, 'job_id': row.job_id})
    saved = m.Submission.get_by_id(row.id)
    assert saved.status == 'RE' and 'secret-input' not in saved.testcase_results


def test_ended_contest_problem_can_be_favorited_but_running_one_cannot(client, practice):
    owner, _, ended = practice
    running = m.Contest.create(title='live', is_public=True, lifecycle_state='RUNNING',
        start_time=datetime.now() - timedelta(days=1), end_time=datetime.now() + timedelta(days=1))
    hidden = m.ContestProblem.create(contest=running, problem_index='A', title='secret title',
        description='x', correct_answer='x')
    assert client.post(f'/favorites/{BASE + hidden.id}', headers=auth(owner)).status_code == 404
    assert client.post(f'/favorites/{BASE + ended.id}', headers=auth(owner)).status_code == 201
    assert client.post(f'/favorites/{BASE + ended.id}', headers=auth(owner)).status_code == 200
    rows = client.get('/favorites', headers=auth(owner)).json['data']
    assert [(row['problem_id'], row['problem_title']) for row in rows] == [(BASE + ended.id, ended.title)]


def test_saved_code_validates_input_and_evicts_whole_problems(client, practice):
    owner, _, _ = practice

    def save(**body):
        return client.put('/user/code', json=body, headers=auth(owner)).status_code

    for body in ({'code': 'x'}, {'problem_id': '7', 'code': 'x'}, {'problem_id': True, 'code': 'x'},
                 {'problem_id': 1, 'code': None}, {'problem_id': 1, 'language': 5, 'code': 'x'},
                 {'problem_id': 1, 'code': 'x' * (128 * 1024 + 1)}):
        assert save(**body) == 400
    assert save(problem_id=1, language='cpp', code='one') == 200
    assert save(problem_id=1, language='python', code='one') == 200
    for problem_id in range(2, 6):
        assert save(problem_id=problem_id, language='cpp', code='x') == 200
    # 第 5 道题新增语言不应淘汰任何题目
    assert save(problem_id=5, language='python', code='x') == 200
    kept = {row.problem_id for row in m.UserCode.select()}
    assert kept == {1, 2, 3, 4, 5}
    assert save(problem_id=6, language='cpp', code='x') == 200
    assert {row.problem_id for row in m.UserCode.select()} == {2, 3, 4, 5, 6}
