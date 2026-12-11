"""投递跟踪独立 Blueprint；页面无需接触登录令牌。"""
from io import BytesIO
from flask import Blueprint, jsonify, request, send_file
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from . import store
from .domain import STAGES, CONNECTION_STATES
from .adapters import sources, source_by_id, UnsupportedSource
from .service import service
from .snapshots import parse_feishu_snapshot
from . import vault
from .adapters import get_adapter

bp = Blueprint('tracking', __name__, url_prefix='/api/tracking')


@bp.before_request
def local_mutations():
    if request.method in ('POST', 'PATCH', 'DELETE'):
        origin = request.headers.get('Origin')
        if request.headers.get('Sec-Fetch-Site') == 'cross-site' or (origin and origin.rstrip('/') != request.host_url.rstrip('/')):
            return jsonify(error='不接受跨站修改请求'), 403
        if request.method != 'DELETE' and not request.is_json:
            return jsonify(error='请使用 JSON 请求'), 415


@bp.errorhandler(ValueError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@bp.errorhandler(LookupError)
def missing(exc):
    return jsonify(error=str(exc)), 404


@bp.errorhandler(UnsupportedSource)
def unsupported(exc):
    return jsonify(error=str(exc)), 422


@bp.errorhandler(RuntimeError)
def conflict(exc):
    return jsonify(error=str(exc)), 409


def body():
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError('请求必须为 JSON 对象')
    return data


@bp.get('/meta')
def meta():
    return jsonify(stages=STAGES, connection_states=CONNECTION_STATES, sources=sources())


@bp.route('/applications', methods=['GET', 'POST'])
def applications():
    if request.method == 'POST':
        app_id = store.create_application(body())
        return jsonify(store.get_application(app_id)), 201
    return jsonify(store.list_applications(request.args.get('query', '').strip(), request.args.get('stage', ''), request.args.get('company', '').strip()))


@bp.route('/applications/<int:app_id>', methods=['GET', 'PATCH'])
def application(app_id):
    if request.method == 'PATCH':
        store.update_application(app_id, body())
    return jsonify(store.get_application(app_id))


@bp.route('/connections', methods=['GET', 'POST'])
def connections():
    if request.method == 'POST':
        data = body()
        source = source_by_id(data.get('source_id', 'manual'))
        connection_id = store.create_connection(data, source)
        return jsonify(store.get_connection(connection_id)), 201
    return jsonify(data=store.list_connections(), tasks=service.snapshot(), runs=store.recent_runs())


@bp.post('/connections/<int:connection_id>/<action>')
def connection_action(connection_id, action):
    store.get_connection(connection_id)
    if action in ('login', 'sync'):
        service.start(connection_id, action)
    elif action in ('finish', 'cancel'):
        service.command(connection_id, action)
    elif action == 'disconnect':
        service.disconnect(connection_id)
    else:
        raise ValueError('未知官网操作')
    return jsonify(status='accepted'), 202


@bp.post('/connections/<int:connection_id>/schedule')
def configure_schedule(connection_id):
    connection = store.get_connection(connection_id)
    data = body()
    enabled = data.get('enabled', False)
    if enabled:
        get_adapter(source_by_id(connection['source_id']))
        if connection['state'] != 'connected' or not vault.load(connection_id):
            raise ValueError('请先完成一次成功的官网同步，再开启自动同步')
    store.set_schedule(connection_id, enabled, data.get('interval_minutes', 240))
    return jsonify(store.get_connection(connection_id))


@bp.post('/connections/<int:connection_id>/snapshot')
def import_snapshot(connection_id):
    connection = store.get_connection(connection_id)
    source = source_by_id(connection['source_id'])
    data = body()
    records = parse_feishu_snapshot(source, data.get('page_url', ''), data.get('page_text', ''))
    if data.get('preview', True) is not False:
        return jsonify(data=records, message='解析预览；尚未写入，不包含登录信息')
    received, changed = store.merge_remote(connection, records, capture_method='snapshot')
    return jsonify(received=received, changed=changed, message='网页快照已保存；不是后台自动同步，未保存登录会话')


@bp.get('/export')
def export():
    records = store.list_applications(request.args.get('query', ''), request.args.get('stage', ''), request.args.get('company', ''))['data']
    wb = Workbook()
    ws = wb.active
    ws.title = '投递进度'
    ws.append(['公司', '岗位', '阶段', '官网原始状态', '投递日期', '面试时间', '轮次', '地点/会议链接', '原始链接', '备注', '数据来源', '最近观察时间'])
    for record in records:
        values = [record[key] for key in ('company_name','job_title','stage_label','remote_status','applied_at','interview_at','interview_round','interview_location','job_url','notes','source_label','last_seen_at')]
        ws.append(values)
        # 官网与人工文本只作为数据，阻止公式注入。
        for cell in ws[ws.max_row]:
            if cell.data_type == 'f':
                cell.data_type = 's'
    for cell in ws[1]:
        cell.font = Font(color='FFFFFF', bold=True)
        cell.fill = PatternFill('solid', fgColor='6366F1')
    for column in ws.columns:
        ws.column_dimensions[column[0].column_letter].width = 24
        for cell in column:
            cell.alignment = Alignment(vertical='top', wrap_text=True)
    ws.freeze_panes = 'A2'
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    return send_file(stream, as_attachment=True, download_name='JobHunter_投递进度.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
