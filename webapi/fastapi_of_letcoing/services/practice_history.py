"""练习数据查询：合并普通题与已结束比赛题的提交历史、个人进度和全站通过率。

普通题提交存于 submissions，比赛结束后并入题库的题目存于 contest_submissions
（contest_eligible=False）。两张表的题目编号空间不同，对外统一使用题库编号。
"""

from peewee import JOIN, SQL, Case, fn

from models.db_models import ContestProblem, ContestSubmission, Submission
from services.judge_state import CANCELLED, SYSTEM_ERROR, TERMINAL_STATES


# 比赛题库题目在题库列表中的编号偏移，避免与静态题号冲突（静态题号从 1001 起）。
LIBRARY_ID_BASE = 1_000_000

REGULAR = 'regular'
LIBRARY = 'library'

# 筛选「判题中」时使用的聚合值，对应全部非终态。
JUDGING = 'judging'
STATUS_FILTERS = TERMINAL_STATES | {JUDGING}

STATS_CACHE_KEY = 'problems:practice_stats:v1'
STATS_CACHE_SECONDS = 120

# 系统异常与取消不是选手的作答结果，不计入通过率。
_JUDGED_STATES = sorted(TERMINAL_STATES - {SYSTEM_ERROR, CANCELLED})


def _library_scope():
    """比赛结束后的练习提交；排除正式参赛提交和重判副本。"""
    return ((ContestSubmission.contest_eligible == False)  # noqa: E712
            & ContestSubmission.rejudge_of.is_null())


def _status_condition(field, status):
    if status == JUDGING:
        return field.not_in(sorted(TERMINAL_STATES))
    return field == status


def _history_sources(user_id, status, language, problem_id):
    regular = (Submission.select(Submission.id.alias('id'), Submission.created_at.alias('created_at'),
                                 SQL("'regular'").alias('source'))
               .where(Submission.user == user_id))
    library = (ContestSubmission.select(ContestSubmission.id.alias('id'),
                                        ContestSubmission.created_at.alias('created_at'),
                                        SQL("'library'").alias('source'))
               .where((ContestSubmission.user == user_id) & _library_scope()))
    if status:
        regular = regular.where(_status_condition(Submission.status, status))
        library = library.where(_status_condition(ContestSubmission.status, status))
    if language:
        regular = regular.where(Submission.language == language)
        library = library.where(ContestSubmission.language == language)
    if problem_id is None:
        return [regular, library]
    if problem_id >= LIBRARY_ID_BASE:
        return [library.where(ContestSubmission.contest_problem == problem_id - LIBRARY_ID_BASE)]
    return [regular.where(Submission.problem == problem_id)]


def list_history(user_id, page, per_page, status=None, language=None, problem_id=None):
    """按提交时间倒序返回 (总数, 当前页记录)；筛选与分页均在数据库完成。"""
    sources = _history_sources(user_id, status, language, problem_id)
    total = sum(source.count() for source in sources)
    combined = sources[0] if len(sources) == 1 else sources[0].union_all(sources[1])
    history = combined.alias('history')
    keys = list(Submission.select(history.c.id, history.c.source).from_(history)
                .order_by(history.c.created_at.desc(), history.c.id.desc())
                .paginate(page, per_page).tuples())
    regular = _load_regular([key for key, source in keys if source == REGULAR])
    library = _load_library([key for key, source in keys if source == LIBRARY])
    rows = [(library if source == LIBRARY else regular).get(key) for key, source in keys]
    return total, [row for row in rows if row]


def _load_regular(ids):
    if not ids:
        return {}
    from pages.problem_data import PROBLEMS
    rows = Submission.select(Submission.id, Submission.problem, Submission.language, Submission.status,
                             Submission.time_used, Submission.created_at).where(Submission.id.in_(ids))
    result = {}
    for row in rows:
        problem = PROBLEMS.get(row.problem_id) or {}
        result[row.id] = {
            'id': row.id, 'source': REGULAR, 'problem_id': row.problem_id,
            'problem_title': problem.get('title') or f'题目 {row.problem_id}',
            'difficulty': problem.get('difficulty'), 'language': row.language, 'status': row.status,
            'time_used': row.time_used,
            'created_at': row.created_at.isoformat() if row.created_at else None,
        }
    return result


def _load_library(ids):
    if not ids:
        return {}
    rows = (ContestSubmission.select(
        ContestSubmission.id, ContestSubmission.contest_problem, ContestSubmission.language,
        ContestSubmission.status, ContestSubmission.cpu_time, ContestSubmission.created_at,
        ContestProblem.id, ContestProblem.title, ContestProblem.difficulty)
        .join(ContestProblem, JOIN.LEFT_OUTER).where(ContestSubmission.id.in_(ids)))
    return {row.id: {
        'id': row.id, 'source': LIBRARY, 'problem_id': LIBRARY_ID_BASE + row.contest_problem_id,
        'problem_title': row.contest_problem.title or f'题目 {row.contest_problem_id}',
        'difficulty': row.contest_problem.difficulty, 'language': row.language, 'status': row.status,
        'time_used': row.cpu_time,
        'created_at': row.created_at.isoformat() if row.created_at else None,
    } for row in rows}


def _accepted(field):
    return fn.SUM(Case(None, ((field == 'AC', 1),), 0))


def user_progress(user_id):
    """当前用户每道题的提交数与通过数，键为题库编号。"""
    progress = {}
    regular = (Submission.select(Submission.problem, fn.COUNT(Submission.id), _accepted(Submission.status))
               .where(Submission.user == user_id).group_by(Submission.problem).tuples())
    for problem_id, submissions, accepted in regular:
        progress[problem_id] = {'submissions': int(submissions), 'accepted': int(accepted or 0)}
    library = (ContestSubmission.select(ContestSubmission.contest_problem, fn.COUNT(ContestSubmission.id),
                                        _accepted(ContestSubmission.status))
               .where((ContestSubmission.user == user_id) & _library_scope())
               .group_by(ContestSubmission.contest_problem).tuples())
    for problem_id, submissions, accepted in library:
        progress[LIBRARY_ID_BASE + problem_id] = {
            'submissions': int(submissions), 'accepted': int(accepted or 0)}
    return progress


def catalog_stats(cache):
    """全站每道题的已判提交数与通过数；聚合结果短时缓存，缓存不可用时直接查询。"""
    cached = cache.get(STATS_CACHE_KEY)
    if isinstance(cached, dict):
        return cached
    stats = {}
    regular = (Submission.select(Submission.problem, fn.COUNT(Submission.id), _accepted(Submission.status))
               .where(Submission.status.in_(_JUDGED_STATES)).group_by(Submission.problem).tuples())
    for problem_id, submissions, accepted in regular:
        stats[str(problem_id)] = {'submissions': int(submissions), 'accepted': int(accepted or 0)}
    library = (ContestSubmission.select(ContestSubmission.contest_problem, fn.COUNT(ContestSubmission.id),
                                        _accepted(ContestSubmission.status))
               .where(ContestSubmission.status.in_(_JUDGED_STATES) & _library_scope())
               .group_by(ContestSubmission.contest_problem).tuples())
    for problem_id, submissions, accepted in library:
        stats[str(LIBRARY_ID_BASE + problem_id)] = {
            'submissions': int(submissions), 'accepted': int(accepted or 0)}
    cache.set(STATS_CACHE_KEY, stats, STATS_CACHE_SECONDS)
    return stats
