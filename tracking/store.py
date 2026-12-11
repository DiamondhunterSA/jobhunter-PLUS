"""SQLite 持久化；所有同步写入在单事务内完成。"""
import json
import uuid
from datetime import datetime, timedelta
from models import get_db_connection
from .domain import now, STAGES, validate_application, text, web_url


def init_tracking_tables(conn):
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS tracking_connections (
            id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, company_name TEXT NOT NULL,
            portal_url TEXT NOT NULL DEFAULT '', account_label TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'not_connected', last_success_at TEXT NOT NULL DEFAULT '',
            last_error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tracking_applications (
            id INTEGER PRIMARY KEY, connection_id INTEGER,
            external_id TEXT NOT NULL, linked_job_id INTEGER,
            company_name TEXT NOT NULL, job_title TEXT NOT NULL, job_url TEXT NOT NULL DEFAULT '',
            applied_at TEXT NOT NULL DEFAULT '', remote_stage TEXT NOT NULL DEFAULT 'unknown',
            remote_status TEXT NOT NULL DEFAULT '', manual_stage TEXT NOT NULL DEFAULT '',
            interview_at TEXT NOT NULL DEFAULT '', interview_round TEXT NOT NULL DEFAULT '',
            interview_location TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
            remote_updated_at TEXT NOT NULL DEFAULT '', last_seen_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(connection_id, external_id)
        );
        CREATE TABLE IF NOT EXISTS tracking_events (
            id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL,
            kind TEXT NOT NULL, stage TEXT NOT NULL, raw_status TEXT NOT NULL DEFAULT '',
            occurred_at TEXT NOT NULL DEFAULT '', observed_at TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS tracking_runs (
            id INTEGER PRIMARY KEY, connection_id INTEGER NOT NULL, state TEXT NOT NULL,
            started_at TEXT NOT NULL, finished_at TEXT NOT NULL DEFAULT '',
            received INTEGER NOT NULL DEFAULT 0, changed INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_tracking_events ON tracking_events(application_id,id);
        CREATE INDEX IF NOT EXISTS idx_tracking_connection ON tracking_applications(connection_id);
    ''')
    columns = {row[1] for row in conn.execute('PRAGMA table_info(tracking_applications)')}
    if 'capture_method' not in columns:
        conn.execute("ALTER TABLE tracking_applications ADD COLUMN capture_method TEXT NOT NULL DEFAULT ''")
    connection_columns = {row[1] for row in conn.execute('PRAGMA table_info(tracking_connections)')}
    for name, definition in {
        'auto_sync':'INTEGER NOT NULL DEFAULT 0', 'sync_interval_minutes':'INTEGER NOT NULL DEFAULT 240',
        'next_sync_at':"TEXT NOT NULL DEFAULT ''", 'sync_failures':'INTEGER NOT NULL DEFAULT 0',
    }.items():
        if name not in connection_columns:
            conn.execute(f'ALTER TABLE tracking_connections ADD COLUMN {name} {definition}')


def _event(conn, app_id, kind, stage, raw='', occurred='', detail=None):
    conn.execute('INSERT INTO tracking_events(application_id,kind,stage,raw_status,occurred_at,observed_at,detail) VALUES (?,?,?,?,?,?,?)',
                 (app_id, kind, stage, raw, occurred, now(), json.dumps(detail or {}, ensure_ascii=False)))


def application(row):
    data = dict(row)
    data['stage'] = data['manual_stage'] or data['remote_stage']
    data['stage_label'] = STAGES.get(data['stage'], '未知')
    data['source_label'] = ('官网网页快照' if data.get('capture_method') == 'snapshot'
                            else '官网同步' if data['connection_id'] else '人工维护')
    return data


def list_applications(query='', stage='', company=''):
    with get_db_connection() as conn:
        rows = conn.execute('''SELECT a.*, c.state AS connection_state, c.last_error AS connection_error,
                           c.last_success_at FROM tracking_applications a
                           LEFT JOIN tracking_connections c ON a.connection_id=c.id
                           ORDER BY a.updated_at DESC,a.id DESC''').fetchall()
    records = [application(row) for row in rows]
    counts = {key: sum(r['stage'] == key for r in records) for key in STAGES}
    filtered = [r for r in records if (not stage or r['stage'] == stage)
                and (not company or company.casefold() in r['company_name'].casefold())
                and (not query or query.casefold() in (r['company_name']+' '+r['job_title']).casefold())]
    return {'data': filtered, 'total': len(filtered), 'counts': counts, 'all_total': len(records)}


def get_application(app_id):
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM tracking_applications WHERE id=?', (app_id,)).fetchone()
        if not row:
            raise LookupError('投递记录不存在')
        data = application(row)
        events = conn.execute('SELECT * FROM tracking_events WHERE application_id=? ORDER BY id DESC', (app_id,)).fetchall()
        data['events'] = [{**dict(e), 'detail': json.loads(e['detail']), 'stage_label': STAGES.get(e['stage'], '未知')} for e in events]
        return data


def create_application(data):
    clean = validate_application(data)
    clean.setdefault('manual_stage', 'saved')
    job_id = data.get('linked_job_id')
    if job_id is not None and (type(job_id) is not int or job_id < 1):
        raise ValueError('关联岗位编号无效')
    with get_db_connection() as conn:
        if job_id:
            job = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not job:
                raise ValueError('关联岗位不存在')
            existing = conn.execute('SELECT id FROM tracking_applications WHERE linked_job_id=?', (job_id,)).fetchone()
            if existing:
                return existing['id']
        values = {**clean, 'external_id': uuid.uuid4().hex, 'linked_job_id': job_id, 'created_at': now(), 'updated_at': now()}
        keys = list(values)
        row = conn.execute(f"INSERT INTO tracking_applications ({','.join(keys)}) VALUES ({','.join('?' for _ in keys)})", list(values.values()))
        _event(conn, row.lastrowid, 'manual_created', clean['manual_stage'] or 'unknown',
               detail={key:value for key,value in clean.items() if key.startswith('interview_') and value})
        return row.lastrowid


def update_application(app_id, data):
    clean = validate_application(data, partial=True)
    with get_db_connection() as conn:
        old = conn.execute('SELECT * FROM tracking_applications WHERE id=?', (app_id,)).fetchone()
        if not old:
            raise LookupError('投递记录不存在')
        changed = {key: value for key, value in clean.items() if old[key] != value}
        if changed:
            conn.execute('UPDATE tracking_applications SET '+','.join(key+'=?' for key in changed)+',updated_at=? WHERE id=?', [*changed.values(), now(), app_id])
            if any(key in changed for key in ('manual_stage', 'interview_at', 'interview_round', 'interview_location')):
                _event(conn, app_id, 'manual_updated', clean.get('manual_stage', old['manual_stage']) or old['remote_stage'], detail=changed)


def list_connections():
    with get_db_connection() as conn:
        return [dict(row) for row in conn.execute('SELECT * FROM tracking_connections ORDER BY id DESC')]


def get_connection(connection_id):
    with get_db_connection() as conn:
        row = conn.execute('SELECT * FROM tracking_connections WHERE id=?', (connection_id,)).fetchone()
        if not row:
            raise LookupError('官网连接不存在')
        return dict(row)


def create_connection(data, source):
    name = text(data.get('company_name', ''), 200)
    if not name:
        raise ValueError('请填写公司名称')
    portal = web_url(source.get('portal_url') or data.get('portal_url', ''), required=True)
    with get_db_connection() as conn:
        row = conn.execute('INSERT INTO tracking_connections(source_id,company_name,portal_url,account_label,state,created_at) VALUES (?,?,?,?,?,?)',
                           (source['id'], name, portal, text(data.get('account_label', ''), 100), 'manual' if source['id'] == 'manual' else 'not_connected', now()))
        return row.lastrowid


def connection_state(connection_id, state, error='', success=False):
    with get_db_connection() as conn:
        sql = 'UPDATE tracking_connections SET state=?,last_error=?'
        values = [state, error]
        if success:
            sql += ',last_success_at=?'
            values.append(now())
        conn.execute(sql+' WHERE id=?', [*values, connection_id])


def begin_run(connection_id):
    with get_db_connection() as conn:
        return conn.execute("INSERT INTO tracking_runs(connection_id,state,started_at) VALUES (?,'running',?)", (connection_id, now())).lastrowid


def finish_run(run_id, state, received=0, changed=0, error=''):
    with get_db_connection() as conn:
        conn.execute('UPDATE tracking_runs SET state=?,received=?,changed=?,error=?,finished_at=? WHERE id=?', (state, received, changed, error, now(), run_id))


def recent_runs():
    with get_db_connection() as conn:
        return [dict(r) for r in conn.execute('SELECT r.*, c.company_name FROM tracking_runs r JOIN tracking_connections c ON c.id=r.connection_id ORDER BY r.id DESC LIMIT 20')]


def recover_interrupted_runs():
    """仅在服务启动时调用；崩溃前的任务不能永久显示同步中。"""
    with get_db_connection() as conn:
        conn.execute("UPDATE tracking_runs SET state='interrupted',finished_at=?,error='应用已重启，请重新同步' WHERE state='running'", (now(),))
        conn.execute("UPDATE tracking_connections SET state='error',last_error='上次同步被中断，原进度保留' WHERE state='syncing'")


def set_schedule(connection_id, enabled, interval=240):
    if type(enabled) is not bool or type(interval) is not int or not 30 <= interval <= 1440:
        raise ValueError('自动同步开关须为布尔值，间隔为30–1440分钟')
    next_time = (datetime.fromisoformat(now()) + timedelta(minutes=interval)).isoformat(timespec='seconds') if enabled else ''
    with get_db_connection() as conn:
        conn.execute('UPDATE tracking_connections SET auto_sync=?,sync_interval_minutes=?,next_sync_at=?,sync_failures=0 WHERE id=?',
                     (int(enabled), interval, next_time, connection_id))


def schedule_after_task(connection_id):
    connection = get_connection(connection_id)
    if not connection['auto_sync']:
        return
    # 会话失效和主动断开时暂停，直到用户重新登录。
    if connection['state'] in ('needs_login', 'not_connected'):
        next_time, failures = '', connection['sync_failures']
    else:
        failures = 0 if connection['state'] == 'connected' else min(connection['sync_failures'] + 1, 6)
        minutes = min(connection['sync_interval_minutes'] * (2 ** failures), 1440)
        next_time = (datetime.fromisoformat(now()) + timedelta(minutes=minutes)).isoformat(timespec='seconds')
    with get_db_connection() as conn:
        conn.execute('UPDATE tracking_connections SET next_sync_at=?,sync_failures=? WHERE id=?', (next_time, failures, connection_id))


def claim_due_schedule(connection_id, expected_next, moment):
    """SQLite 比较并更新，避免多个调度器同时取得同一到期任务。"""
    lease_end = (datetime.fromisoformat(moment) + timedelta(minutes=10)).isoformat(timespec='seconds')
    with get_db_connection() as conn:
        result = conn.execute('''UPDATE tracking_connections SET next_sync_at=?
            WHERE id=? AND auto_sync=1 AND next_sync_at=? AND next_sync_at<=?
            AND state IN ('connected','error')''', (lease_end, connection_id, expected_next, moment))
        return result.rowcount == 1


def queue_startup_sync(connection_id, moment):
    """启动时将已开启且可尝试的连接置为到期，不累计关机期间的轮次。"""
    with get_db_connection() as conn:
        conn.execute('''UPDATE tracking_connections SET next_sync_at=?
            WHERE id=? AND auto_sync=1 AND state IN ('connected','error')''', (moment, connection_id))


def merge_remote(connection, records, capture_method='adapter'):
    """先校验整批，再事务更新。空列表不删除；人工阶段和备注不覆盖。"""
    valid = []
    seen = set()
    for raw in records:
        external_id = text(raw.get('external_id', ''), 300)
        if not external_id:
            raise ValueError('官网未提供稳定申请编号，暂停同步以避免重复记录')
        if external_id in seen:
            continue
        seen.add(external_id)
        clean = validate_application({**raw, 'company_name': connection['company_name']})
        clean.pop('notes', None)
        clean.pop('manual_stage', None)
        clean.update(external_id=external_id, remote_stage=raw.get('remote_stage', 'unknown'),
                     remote_status=text(raw.get('remote_status', '')), remote_updated_at=text(raw.get('remote_updated_at', '')),
                     capture_method=capture_method)
        if clean['remote_stage'] not in STAGES:
            clean['remote_stage'] = 'unknown'
        valid.append(clean)
    changed = 0
    with get_db_connection() as conn:
        for record in valid:
            old = conn.execute('SELECT * FROM tracking_applications WHERE connection_id=? AND external_id=?', (connection['id'], record['external_id'])).fetchone()
            if not old and record.get('applied_at'):
                opposite = 'snapshot' if capture_method == 'adapter' else 'adapter'
                matches = conn.execute('''SELECT * FROM tracking_applications WHERE connection_id=?
                                       AND job_title=? AND applied_at=? AND capture_method=?''',
                                       (connection['id'], record['job_title'], record['applied_at'], opposite)).fetchall()
                if len(matches) > 1:
                    raise ValueError('快照与官网记录存在多个关联候选，请人工核对')
                if len(matches) == 1:
                    if capture_method == 'snapshot':
                        continue  # 已有官方编号的记录不由无编号快照覆盖。
                    old = matches[0]  # 公司连接、标题和投递日期均唯一匹配，保留原ID及备注。
            if old:
                difference = {key:value for key,value in record.items() if old[key] != value}
                conn.execute('UPDATE tracking_applications SET last_seen_at=? WHERE id=?', (now(), old['id']))
                if not difference:
                    continue
                conn.execute('UPDATE tracking_applications SET '+','.join(k+'=?' for k in difference)+',updated_at=? WHERE id=?', [*difference.values(), now(), old['id']])
                app_id = old['id']
            else:
                values = {**record, 'connection_id':connection['id'], 'created_at':now(), 'updated_at':now(), 'last_seen_at':now()}
                app_id = conn.execute(f"INSERT INTO tracking_applications ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", list(values.values())).lastrowid
                difference = record
            changed += 1
            kind = ('snapshot_changed' if old else 'snapshot_created') if capture_method == 'snapshot' else ('remote_changed' if old else 'remote_created')
            _event(conn, app_id, kind, record['remote_stage'], record['remote_status'], record['remote_updated_at'], difference)
    return len(valid), changed
