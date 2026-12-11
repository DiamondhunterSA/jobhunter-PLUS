/* 投递中心独立组件；不向页面暴露 cookie、会话或官网响应正文。 */
const TrackingCenter = {
    template: '#tracking-template',
    setup() {
        const {ref, reactive, computed, onMounted, onUnmounted} = Vue;
        const records = ref([]), connections = ref([]), tasks = ref([]), runs = ref([]);
        const meta = reactive({stages:{}, connection_states:{}, sources:[]});
        const counts = ref({}), allTotal = ref(0);
        const query = ref(''), stage = ref(''), loading = ref(false), saving = ref(false);
        const message = ref(''), error = ref('');
        const showEditor = ref(false), showConnections = ref(false), selected = ref(null);
        const editingId = ref(null), form = reactive({});
        const snapshotForm = reactive({connection_id:'', page_url:'', page_text:''});
        const snapshotPreview = ref([]);
        const connectionForm = reactive({source_id:'sii', company_name:'上海创智学院', account_label:'', portal_url:''});
        let timer, requestSequence = 0;

        async function api(path, method='GET', data) {
            const options = {method};
            if (data !== undefined) {
                options.headers = {'Content-Type':'application/json'};
                options.body = JSON.stringify(data);
            }
            const response = await fetch('/api/tracking' + path, options);
            const result = await response.json();
            if (!response.ok) throw new Error(result.error || '操作失败，请重试');
            return result;
        }
        const filterParams = computed(() => new URLSearchParams({query:query.value || '', stage:stage.value || ''}).toString());
        const summary = computed(() => [
            {label:'全部记录', value:allTotal.value, icon:'bi-collection', stage:''},
            {label:'待投递', value:counts.value.saved || 0, icon:'bi-bookmark', stage:'saved'},
            {label:'面试中', value:counts.value.interview || 0, icon:'bi-chat-dots', stage:'interview'},
            {label:'已获 Offer', value:counts.value.offer || 0, icon:'bi-stars', stage:'offer'}
        ]);
        const upcoming = computed(() => records.value.filter(r=>r.interview_at && Date.parse(r.interview_at)>=Date.now())
            .sort((a,b)=>Date.parse(a.interview_at)-Date.parse(b.interview_at)).slice(0,3));

        async function loadRecords() {
            const sequence = ++requestSequence;
            loading.value = true;
            try {
                const result = await api('/applications?' + filterParams.value);
                if (sequence !== requestSequence) return;
                records.value = result.data;
                counts.value = result.counts;
                allTotal.value = result.all_total;
            } catch(e) { error.value = e.message; }
            finally { if (sequence === requestSequence) loading.value = false; }
        }
        async function loadConnections() {
            const result = await api('/connections');
            connections.value = result.data; tasks.value = result.tasks; runs.value = result.runs;
        }
        async function refresh() {
            error.value = '';
            try { await Promise.all([loadRecords(), loadConnections()]); }
            catch(e) { error.value = e.message; }
        }
        function date(value, onlyDate=false) {
            if (!value) return '未知';
            if (onlyDate) return value;
            const parsed = new Date(value);
            return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString('zh-CN', {timeZone:'Asia/Shanghai', hour12:false});
        }
        function localInput(value) {
            if (!value) return '';
            return new Date(Date.parse(value)+8*3600000).toISOString().slice(0,16);
        }
        function openCreate(job) {
            editingId.value = null;
            Object.keys(form).forEach(k=>delete form[k]);
            Object.assign(form, {company_name:job?.company_name || '', job_title:job?.job_title || '', job_url:job?.job_url || '',
                manual_stage:'saved', applied_at:'', interview_at:'', interview_round:'', interview_location:'', notes:''});
            if (job?.id) form.linked_job_id = job.id;
            error.value = ''; showEditor.value = true;
        }
        function openEdit(record) {
            editingId.value = record.id;
            Object.keys(form).forEach(k=>delete form[k]);
            for (const key of ['company_name','job_title','job_url','manual_stage','applied_at','interview_round','interview_location','notes']) form[key] = record[key];
            form.interview_at = localInput(record.interview_at);
            error.value = ''; showEditor.value = true;
        }
        async function saveRecord() {
            saving.value = true; error.value = '';
            try {
                const payload = {...form};
                if (payload.interview_at) payload.interview_at += '+08:00';
                const result = await api('/applications' + (editingId.value ? '/' + editingId.value : ''), editingId.value ? 'PATCH' : 'POST', payload);
                showEditor.value = false;
                message.value = editingId.value ? '投递记录已更新' : '已加入跟踪；待投递不代表已在官网提交';
                if (selected.value?.id === result.id) selected.value = result;
                await loadRecords();
            } catch(e) { error.value = e.message; }
            finally { saving.value = false; }
        }
        async function details(record) {
            try { selected.value = await api('/applications/' + record.id); }
            catch(e) { error.value = e.message; }
        }
        function sourceChanged() {
            const source = meta.sources.find(s=>s.id === connectionForm.source_id);
            connectionForm.company_name = source?.id === 'manual' ? '' : source?.name || '';
            connectionForm.portal_url = source?.portal_url || '';
        }
        function openConnections() {
            showConnections.value = true;
            error.value = '';
        }
        async function addConnection() {
            saving.value = true; error.value = '';
            try { await api('/connections', 'POST', {...connectionForm}); await loadConnections(); message.value='官网连接已添加'; }
            catch(e) { error.value = e.message; }
            finally { saving.value = false; }
        }
        async function readSnapshot(preview=true) {
            error.value = ''; saving.value = true;
            try {
                if (!snapshotForm.connection_id) throw new Error('请先选择对应的官网连接');
                const result = await api('/connections/' + snapshotForm.connection_id + '/snapshot', 'POST', {...snapshotForm, preview});
                if (preview) snapshotPreview.value = result.data;
                else {
                    snapshotPreview.value = [];
                    snapshotForm.page_text = '';
                    message.value = result.message + `；读取${result.received}条，变化${result.changed}条`;
                    await loadRecords();
                }
            } catch(e) { error.value = e.message; snapshotPreview.value=[]; }
            finally { saving.value = false; }
        }
        function taskFor(connection) { return tasks.value.find(t=>t.connection_id === connection.id); }
        function sourceFor(connection) { return meta.sources.find(s=>s.id === connection.source_id); }
        async function action(connection, name) {
            error.value = ''; saving.value = true;
            try {
                await api('/connections/' + connection.id + '/' + name, 'POST', {});
                message.value = name === 'login' ? '正在打开独立浏览器，请自行登录并进入投递记录页' : name === 'disconnect' ? '已移除本机会话，投递历史仍保留' : '操作已提交';
                await loadConnections();
            } catch(e) { error.value=e.message; }
            finally { saving.value=false; }
        }
        async function saveSchedule(connection, enabled) {
            saving.value=true; error.value='';
            try {
                await api('/connections/'+connection.id+'/schedule','POST',{
                    enabled, interval_minutes:Number(connection.sync_interval_minutes || 240)
                });
                await loadConnections();
                message.value=enabled ? '自动同步已开启：每次启动立即更新，运行期间按间隔同步；关机后停止' : '自动同步已关闭';
            } catch(e) { error.value=e.message; }
            finally { saving.value=false; }
        }
        function exportRecords() { window.open('/api/tracking/export?' + filterParams.value, '_blank'); }
        function eventLabel(event) {
            return {manual_created:'人工建立记录', manual_updated:'人工更新', remote_created:'官网首次读取', remote_changed:'官网进度变化',snapshot_created:'官网网页快照',snapshot_changed:'官网网页快照更新'}[event.kind] || '进度记录';
        }
        onMounted(async () => {
            if (window.location.hash === '#tracking-connections') openConnections();
            try { Object.assign(meta, await api('/meta')); await refresh(); }
            catch(e) { error.value = e.message; }
            timer = setInterval(async () => {
                if (!tasks.value.some(t=>t.state === 'running')) return;
                try {
                    await loadConnections();
                    if (!tasks.value.some(t=>t.state === 'running')) {
                        await loadRecords();
                        if (selected.value) await details(selected.value);
                    }
                } catch(e) { error.value = e.message; }
            }, 2500);
        });
        onUnmounted(()=>clearInterval(timer));
        return {records,connections,tasks,runs,meta,counts,allTotal,query,stage,loading,saving,message,error,showEditor,showConnections,
            selected,form,editingId,connectionForm,summary,upcoming,date,refresh,loadRecords,openCreate,openEdit,saveRecord,details,
            sourceChanged,addConnection,taskFor,sourceFor,action,exportRecords,eventLabel,openConnections,snapshotForm,snapshotPreview,readSnapshot,saveSchedule};
    }
};
