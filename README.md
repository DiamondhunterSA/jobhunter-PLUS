# JobHunter — 实习与校招岗位聚合平台

JobHunter 面向应届毕业生和实习生，在本地聚合公开招聘岗位。你可以用关键词或中文语义搜索岗位，按公司、城市和岗位类型等条件筛选，查看原始职位链接，并将结果导出为 Excel。

> **投递进度自动追踪正在施工中。** 「投递进度」中的手动记录、阶段更新、面试安排和时间线已可使用。招聘官网自动同步仍处于试验阶段，目前只有上海创智学院完成了小范围验证，华为和字节跳动的个人投递页仍待适配验证。

## 功能

| 功能 | 说明 |
| --- | --- |
| 岗位采集 | 支持 BOSS 直聘公开实习和校招列表、实习僧、国家大学生就业服务平台、已适配的企业招聘官网和公开招聘 API。采集时逐批更新岗位列表，岗位按原始链接去重。 |
| 本地检索 | 支持关键词、中文语义和混合模式，以及公司、地点、岗位类型、学历、来源等筛选条件。 |
| 岗位详情 | 展示采集到的职责、要求和原始链接，标记描述的完整性。 |
| 导入与导出 | 支持手动导入 JSON 岗位和按筛选结果导出 Excel。 |
| 投递记录 | 可从岗位卡片加入跟踪，也可手动新增。支持阶段、面试安排、备注、时间线和独立的 Excel 导出。 |

各招聘网站的访问条件和页面结构会影响采集结果。

## 快速开始

建议使用 Python 3.10。以下命令适用于 Windows PowerShell。

```powershell
git clone https://github.com/DiamondhunterSA/jobhunter-.git JobHunter
Set-Location JobHunter

python -m venv .venv
$jobhunterPython = '.\.venv\Scripts\python.exe'
& $jobhunterPython -m pip install -r requirements.txt
& $jobhunterPython -m playwright install chromium
& $jobhunterPython -m flask --app app:create_app run --host 127.0.0.1 --port 5003
```

打开浏览器访问 <http://127.0.0.1:5003>。如果端口已被占用，可以将 `--port 5003` 改为其他端口。首次启动会创建空的 SQLite 数据库。

在 macOS 或 Linux 上，将命令中的 Python 路径替换为 `./.venv/bin/python`，并使用对应的 Shell 语法。官网登录会话的持久化使用 Windows DPAPI。

### 启用中文语义检索

在同一个 Python 环境中安装可选依赖，再下载默认模型 `BAAI/bge-small-zh-v1.5`。

```powershell
& $jobhunterPython -m pip install -r requirements-semantic.txt
& $jobhunterPython prepare_model.py
```

模型下载到 `.models/`，推理在本机 CPU 运行。重启服务后，可以在搜索模式中选择「语义」或「混合」。模型尚未就绪时，系统会先返回关键词结果并显示提示。

## 使用指南

1. 在「岗位发现」选择数据源并点击「开始抓取」，或使用「人工导入」添加已有岗位。
2. 输入关键词和筛选条件，点击「搜索本地岗位」。搜索范围是已经入库的岗位，采集范围可以通过本次采集词列表调整。
3. 打开岗位详情查看原始来源、职责和要求，或点击「导出 Excel」保存当前筛选结果。
4. 点击岗位卡片的「加入投递跟踪」，再到「投递进度」记录阶段、面试和备注。新建的关联记录默认为「待投递」。

人工导入时，每条岗位至少需要 `job_title`、`company_name` 和 `job_url`。接口 `POST /api/jobs/import` 接受 `{"jobs": [...]}`，一次最多 500 条。已有原始链接的岗位会被更新。

### 投递进度自动追踪

| 招聘来源 | 当前进度 |
| --- | --- |
| 上海创智学院 | 已验证小范围的登录后同步。一次手动同步成功后，可在 Windows 上试用定时同步。 |
| 华为 | 已登记招聘入口，个人投递页待登录验证。 |
| 字节跳动 | 已登记校园招聘入口，个人投递页待登录验证。 |

可在「官网连接」打开独立浏览器，登录后进入投递记录页，再回到 JobHunter 完成登录。自动同步默认关闭，仅在服务运行时执行。手动维护的阶段和个人备注会保留。

飞书招聘的部分应聘记录页面可通过「导入应聘记录网页文本」手动保存快照。快照需要手动刷新。JobHunter 提供投递记录和进度管理，提交申请、撤回和确认面试在招聘官网办理。

投递记录和备注存于本地 SQLite。Windows 上保存的登录会话使用当前用户的 DPAPI 加密，存放于 `.tracking_sessions/`。

## 配置

| 配置 | 用途 |
| --- | --- |
| `config/company_urls.json` | 企业招聘入口，可用 `intern_url` 补充已确认的公开实习列表。 |
| `config/query_expansions.json` | 本地维护的采集扩展词。 |
| `config/tracking_sources.json` | 官网跟踪入口、适配器及验证状态。 |
| `JOBHUNTER_DATABASE` | 自定义 SQLite 路径，默认使用项目目录下的 `job_aggregator.db`。 |
| `JOBHUNTER_SEMANTIC` | 设为 `0` 可关闭语义检索。 |
| `JOBHUNTER_AI_ENABLED` | 默认关闭。设为 `1` 可启用手动触发的 AI 岗位评估。 |

可选 AI 评估还需通过环境变量设置 `JOBHUNTER_AI_URL`、`JOBHUNTER_AI_KEY` 和 `JOBHUNTER_AI_MODEL`。点击评估按钮时，当前候选岗位及填写的求职背景会发送给所配置的服务。API 密钥通过环境变量提供。

## 开发

```text
app.py、config.py、models.py   Flask 入口、应用配置与 SQLite 数据层
crawler/                     公开岗位采集与解析
search_engine.py              关键词、语义和混合检索
tracking/                    投递记录、官网适配器与同步调度
templates/、static/           页面模板、样式和 Vue 3
config/                      招聘入口和检索配置
tests/、scripts/              自动化测试和本地验证脚本
```

Flask 提供 `GET /api/jobs`、`GET /api/jobs/<id>`、`POST /api/crawl`、`GET /api/crawl/status` 和 `GET /api/export` 等接口。项目使用 SQLite 存储数据，前端 Vue 运行时随源码提供。

运行检索和投递记录测试。语义测试需要先准备模型。

```powershell
& $jobhunterPython -m unittest tests.test_search tests.test_tracking -v
```

欢迎通过 Pull Request 补充企业招聘入口，或提交针对公开岗位列表的适配器。请在说明中注明数据源和验证范围。检索设计和早期验证记录见 [IMPLEMENTATION.md](IMPLEMENTATION.md)。

## 许可证

项目使用 [MIT 许可证](LICENSE)。
