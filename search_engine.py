"""本地 CPU 向量检索、内容缓存与独立候选融合。无付费调用。"""
import hashlib
import json
import math
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from config import BASE_DIR, NCSS_AREA_CODES
from models import get_db_connection, query_jobs

EXPANSION_FILE = Path(BASE_DIR) / 'config' / 'query_expansions.json'
_lock = threading.Lock()
_model = None
_state = {'status': 'idle', 'message': '模型尚未加载'}


def expansions(query):
    config = json.loads(EXPANSION_FILE.read_text(encoding='utf-8'))
    terms = [query.strip()] if query.strip() else []
    for word, related in config.items():
        if word in query:
            terms.extend([word] + related)
    return list(dict.fromkeys(terms))[:12]


def model_name():
    return os.environ.get('JOBHUNTER_EMBED_MODEL', 'BAAI/bge-small-zh-v1.5')


def model_key():
    return model_name() + ':' + os.environ.get('JOBHUNTER_EMBED_VERSION', '1') + ':chunks400-v1'


def load_model(allow_download=False):
    global _model
    with _lock:
        if _model is not None:
            return
        _state.update(status='loading', message='正在加载 CPU 中文向量模型')
        try:
            from fastembed import TextEmbedding
            _model = TextEmbedding(model_name(), cache_dir=str(Path(BASE_DIR) / '.models'),
                                   threads=2, providers=['CPUExecutionProvider'],
                                   local_files_only=not allow_download)
            _state.update(status='ready', message='CPU 中文向量模型已就绪')
        except Exception:
            _state.update(status='unavailable', message='向量模型不可用，请安装可选依赖并运行 prepare_model.py；已降级关键词检索')


def status():
    return {**_state, 'model': model_name(), 'model_key': model_key()}


def content_text(job):
    # 公司名独立保留在元数据，避免公司名将无关岗位抬高。
    return '\n'.join(str(job.get(f) or '') for f in ('job_title', 'responsibilities', 'requirements', 'job_desc'))


def content_hash(job):
    return hashlib.sha256(content_text(job).encode('utf-8')).hexdigest()


def _chunks(job):
    body = '\n'.join(dict.fromkeys(str(job.get(f) or '') for f in ('responsibilities', 'requirements', 'job_desc'))).strip()
    title = job.get('job_title', '')
    return [title + '\n' + body[i:i + 400] for i in range(0, len(body), 350)] or [title]


def vectors(jobs):
    result = {}
    key = model_key()
    with get_db_connection() as conn:
        cached = {r['job_id']: dict(r) for r in conn.execute('SELECT * FROM job_vectors WHERE model_key=?', (key,))}
    pending = [job for job in jobs if job['id'] not in cached or cached[job['id']]['content_hash'] != content_hash(job)]
    for job in jobs:
        if job not in pending:
            result[job['id']] = json.loads(cached[job['id']]['vector'])
    # 编码时不持有 SQLite 写锁。
    for job in pending:
        vecs = [v.tolist() for v in _model.embed(_chunks(job), batch_size=16)]
        with get_db_connection() as conn:
            conn.execute('INSERT OR REPLACE INTO job_vectors VALUES (?,?,?,?,?)',
                         (job['id'], key, content_hash(job), json.dumps(vecs), datetime.now().isoformat()))
        result[job['id']] = vecs
    return result


def cosine(a, b):
    if len(a) != len(b):
        raise ValueError('向量维度不一致')
    denom = math.sqrt(sum(x*x for x in a) * sum(x*x for x in b))
    return sum(x*y for x, y in zip(a, b)) / denom if denom else 0.0


def parse_query(query, filters):
    filters = dict(filters)
    inferred = {}
    cities = sorted({k.split('-')[-1] for k in NCSS_AREA_CODES if k != '全国'}, key=len, reverse=True)
    # 仅对完整需求解析硬条件；单关键词不猜个人条件。
    if len(query) > 8:
        cities = [c for c in cities if c in query]
        if cities and not filters.get('location'):
            filters['location'] = ','.join(cities)
            inferred['location'] = filters['location']
        if '实习' in query and filters.get('job_type', 'all') == 'all':
            filters['job_type'] = 'intern'
            inferred['job_type'] = 'intern'
        elif '校招' in query and filters.get('job_type', 'all') == 'all':
            filters['job_type'] = 'graduate'
            inferred['job_type'] = 'graduate'
    return filters, inferred


def literal_terms(query):
    if len(query) <= 8 and ' ' not in query:
        return [query] if query else []
    known = expansions(query)[1:]
    # 此处只取需求实际提到的词，不把扩展词伪装为原词命中。
    terms = [x for x in known if x.lower() in query.lower()]
    words = re.split(r'[\s,，、。；;]+', query)
    terms.extend(w for w in words if w and len(w) <= 8 and w not in ('我想找', '偏'))
    return list(dict.fromkeys(terms)) or [query]


def explain(job, query, profile, filters):
    text = content_text(job)
    terms = expansions(query)
    hits = []
    evidence = []
    for field, label in [('job_title', '标题'), ('responsibilities', '职责'), ('requirements', '要求'), ('job_desc', '描述'), ('company_name', '公司')]:
        value = str(job.get(field) or '')
        matched = [t for t in literal_terms(query) if t.lower() in value.lower()]
        if matched:
            hits.append(label)
    for line in re.split(r'[\n。；]', text):
        if any(t.lower() in line.lower() for t in terms if t):
            evidence.append(line.strip())
    job['hit_fields'] = hits
    job['evidence'] = list(dict.fromkeys(evidence))[:3]
    job['reason'] = ('关键词命中：' + '、'.join(hits)) if hits else '向量模型识别职责相关性，请核对岗位原文'
    job['uncertainties'] = []
    if job.get('description_status') != 'complete':
        job['uncertainties'].append('描述不完整：' + (job.get('description_error') or '完整性未知'))
    job['conditions'] = {label: ('未知' if not job.get(field) or job.get(field) == 'unknown' else str(job[field]))
                         for field, label in [('location', '城市'), ('education', '学历'), ('job_type', '类型')]}
    job['conditions']['实习时长'] = '未知（请核对要求原文）'
    if filters.get('location') and job.get('location'):
        met = any(city in job['location'] for city in filters['location'].split(','))
        job['conditions']['城市'] += '（满足明确条件）' if met else '（不满足明确条件）'
    if filters.get('job_type') in ('intern', 'graduate'):
        job['conditions']['类型'] += '（满足明确条件）' if job.get('job_type') == filters['job_type'] else '（未知或不满足）'
    duration = re.search(r'(\d+)\s*个?月', job.get('requirements') or job.get('job_desc') or '')
    available = re.search(r'(\d+)\s*个?月', profile)
    if duration:
        job['conditions']['实习时长'] = duration.group(0) + ('（满足）' if available and int(available[1]) >= int(duration[1]) else '（不满足）' if available else '（个人可实习时长未知）')
    degrees = ['大专', '本科', '硕士', '博士']
    declared = next((i for i in range(3, -1, -1) if degrees[i] in profile), None)
    required_degree = next((i for i, word in enumerate(degrees) if word in (job.get('education') or '')), None)
    if declared is not None and required_degree is not None:
        job['conditions']['学历'] += '（满足）' if declared >= required_degree else '（不满足）'
    skills = ('Python', 'C++', 'ROS', 'VLA', 'PyTorch', '模仿学习', '强化学习', '运动规划')
    required = [s for s in skills if s.lower() in (job.get('requirements') or text).lower()]
    job['background_status'] = '仅判断方向，未提供个人背景' if not profile else '按用户提供的技能文本核对，未判断录用概率'
    job['matched_skills'] = [s for s in required if profile and s.lower() in profile.lower()]
    job['missing_requirements'] = [s for s in required if profile and s.lower() not in profile.lower()]


def search_jobs(keyword='', mode='keyword', profile='', sort='relevance', page=1, per_page=20, **filters):
    if mode not in ('keyword', 'semantic', 'hybrid'):
        raise ValueError('搜索模式必须为 keyword、semantic 或 hybrid')
    query = keyword.strip()
    filters, inferred = parse_query(query, filters)
    # 复用原有所有结构化筛选，语义候选不受 keyword SQL 条件限制。
    pool = query_jobs(page=1, per_page=1000000, **filters)['data']
    terms = literal_terms(query)
    def kw_score(job):
        return sum(weight for field, weight in [('job_title', 3), ('job_desc', 2), ('responsibilities', 2), ('requirements', 2), ('company_name', .1)]
                   if any(t.lower() in str(job.get(field) or '').lower() for t in terms))
    lexical = sorted([(j, kw_score(j)) for j in pool if not query or kw_score(j) > 0], key=lambda x: x[1], reverse=True)
    semantic = []
    effective = mode
    state = {'status': 'disabled', 'message': '关键词模式，未调用模型'}
    if query and mode != 'keyword':
        if os.environ.get('JOBHUNTER_SEMANTIC', '1') == '0':
            state = {'status': 'disabled', 'message': '语义功能已关闭，已降级关键词检索'}
        elif _state['status'] == 'idle':
            _state.update(status='loading', message='正在加载 CPU 模型，本次先返回关键词结果')
            threading.Thread(target=load_model, daemon=True).start()
            state = status()
        elif _model is None:
            state = status()
        else:
            try:
                semantic_pool = [j for j in pool if any(str(j.get(f) or '').strip() for f in ('job_desc', 'responsibilities', 'requirements'))]
                with _lock:
                    q = list(_model.query_embed([query]))[0].tolist()
                    cache = vectors(semantic_pool)
                minimum = float(os.environ.get('JOBHUNTER_SEMANTIC_MIN', '0.35'))
                semantic = sorted([(j, max(cosine(q,v) for v in cache[j['id']])) for j in semantic_pool], key=lambda x:x[1], reverse=True)
                semantic = [(j, s) for j,s in semantic if s >= minimum][:200]
                state = status()
                if len(semantic_pool) < len(pool):
                    state['message'] += f'；{len(pool)-len(semantic_pool)}条缺少正文，未进行语义判断'
            except Exception:
                state = {'status': 'error', 'message': '向量编码失败，已降级关键词检索'}
        if state['status'] != 'ready':
            effective = 'keyword'
    selected = {}
    lists = [lexical] if effective == 'keyword' or not query else [semantic] if effective == 'semantic' else [lexical, semantic]
    for items in lists:
        for rank, (job, score) in enumerate(items, 1):
            row = selected.setdefault(job['id'], {**job, 'relevance_score': 0, 'semantic_similarity': None})
            weight = .15 if items is lexical and query and kw_score(job) <= .1 else 1.0
            row['relevance_score'] += weight/(60+rank)
            if items is semantic:
                row['semantic_similarity'] = round(score, 4)
    rows = sorted(selected.values(), key=lambda j:j['relevance_score'], reverse=True)
    if sort == 'date' or not query:
        rows.sort(key=lambda j:(j.get('publish_date') or '',j['created_at']), reverse=True)
    page = max(1, int(page)); per_page = max(1, int(per_page))
    output = rows[(page-1)*per_page:page*per_page]
    for job in output:
        job['relevance_score'] = round(job['relevance_score'], 6)
        explain(job, query, profile, filters)
    return {'data': output, 'total': len(rows), 'page': page, 'per_page': per_page,
            'search_status': state, 'effective_mode': effective, 'requested_mode': mode,
            'query_expansions': expansions(query), 'inferred_filters': inferred,
            'candidate_counts': {'keyword': len(lexical), 'semantic': len(semantic)},
            'corpus_count': len(pool)}
