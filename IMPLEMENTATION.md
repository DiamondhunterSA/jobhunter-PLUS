# 本地实现与验证记录

验证日期：2026-10-15（Asia/Shanghai）。以 D:\JobHunter-main 本地代码为准。

## 初始问题与实际实现

- 初始 SQLite 岗位数为 0，日志显示所有来源因 Chromium 缺失启动失败。原状态忽略子来源异常，仍报告“完成”。已安装浏览器到 `.browsers`，改为显示异常和零结果提示。
- 原 `/api/jobs` 是本地 SQLite 筛选，覆盖标题、公司、job_desc；不采集外站。本次增加职责、要求字段和三种检索模式，采集仍必须点击“开始抓取”。
- 原代码没有语义检索、AI、模型配置或向量缓存。本次使用免费中文 BGE ONNX 模型，CPU 两线程，不需要 GPU、训练或额外数据库服务。
- 腾讯 `recruitLabelName`、滴滴 `deptName` 原来被当作描述，现排除；API 字段 duty/requirement 分别保留，所有列表内容保守标记 partial，并尝试公共详情页。未猜测未核实的详情 API。
- 原实习僧/国家平台/官网/API 描述截到 2000/3000 字，现完整保存清洗后的文本。仅明确标题可拆分职责和要求；没有明确标题就保留整段。
- 国家平台和实习僧补抓详情后再推送数据库。去掉 Flask 中实习僧重复的第二轮详情访问。

## 启动与依赖

本机已准备 `.deps`、`.browsers`、`.models`，专用环境没有被覆盖。启动：

```powershell
cd D:\JobHunter-main
.\start.ps1
# 如果 5003 已被原实例占用：
.\start.ps1 -Port 5004
```

首页为 http://127.0.0.1:5003 。当前验证实例使用 5004；原来的服务需重启才能载入修改。

在其他机器重新安装：

```powershell
$py = 'D:\python_env\jobhunter\python.exe'
& $py -m pip install -r requirements.txt
& $py -m pip install --target .deps -r requirements-semantic.txt
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\.browsers"
& $py -m playwright install chromium
& $py prepare_model.py
& $py -m unittest tests.test_search -v
```

`prepare_model.py` 显式下载模型。搜索只加载本地模型，不自动下载或调用付费 API。缺失正文的岗位不进入语义候选，仍可通过标题关键词检索并显示未知。默认 BAAI/bge-small-zh-v1.5，FastEmbed 0.7.4。模型依据：[FastEmbed 官方模型定义](https://github.com/qdrant/fastembed/blob/main/fastembed/text/onnx_embedding.py)。模型每段有 token 上限；实现用 400 字、350 字步长分段，以段向量最高相似度检索，不截断数据库原文。

环境变量（设置后重启服务）：

| 变量 | 默认与用途 |
|---|---|
| JOBHUNTER_SEMANTIC | `1`；设 `0` 关闭向量功能 |
| JOBHUNTER_EMBED_MODEL | `BAAI/bge-small-zh-v1.5`；必须为 FastEmbed 支持的中文/多语言模型 |
| JOBHUNTER_EMBED_VERSION | `1`；权重或编码策略升级时递增，失效旧缓存 |
| JOBHUNTER_SEMANTIC_MIN | `0.35`；是召回阈值，不是概率，需按实际数据调整 |
| JOBHUNTER_DATABASE | 可选择另一个 SQLite 文件；默认原数据库 |
| JOBHUNTER_AI_ENABLED | 默认 `0`；显式设为 `1` 才显示 AI 调用按钮 |
| JOBHUNTER_AI_URL | 完整 chat-completions 兼容端点 URL |
| JOBHUNTER_AI_KEY | 环境变量密钥，不写入代码或日志 |
| JOBHUNTER_AI_MODEL | 所配置服务的模型名称 |

AI 只在点击按钮时评估当前前5条候选，可能产生服务费用，本次没有执行付费请求。岗位网页和背景均作为不可信数据传入；返回证据必须逐字存在于原文，否则方向分数未知。成功请求未实测，不保证任意供应商协议兼容。个人背景的确定性技能对照在本地完成；不是完整简历评估，未提供背景时只判断方向。背景保存在当前浏览器 localStorage，搜索以 POST 请求体发送本机后端，避免进入 URL 日志；点击 AI 后会发送到用户配置的服务。

## “机器人”完整测试

1. 打开首页，输入 `机器人`，按 Enter 或点击“搜索本地岗位”。这一步只检索已经入库的岗位。
2. 可切换关键词、语义、混合，并选择相关性排序。首次语义请求后台加载模型，此次先返回关键词结果；显示就绪后再搜索。失效/禁用时明确显示降级。
3. 展开本次采集词列表，可修改逗号分隔词。持久配置在“修改持久扩展词”或 `config/query_expansions.json`。每次最多12词；有扩展需求时每词最多3页。词只在采集时扩大外站召回，不伪装成关键词模式原词命中。
4. 如需扩大库，选择实习僧或国家平台，点击“开始抓取”。API 根据配置中已知关键词参数使用扩展词，不支持关键词的接口采公开列表一次；官网采集公开列表一次。多个扩展请求会按 URL 去重，已补齐的完整内容不会被摘要覆盖。
5. 完整需求示例：`我想找上海的机器人算法实习，偏机械臂操作、模仿学习和 VLA`。常见城市及实习/校招从需求提取，侧栏已有显式筛选优先；结构化条件严格过滤，未知不会当作满足。其他复杂自然语言条件暂需用侧栏设置或人工核对。
6. 展开岗位看原文、职责/要求、证据、来源、更新时间、完整性、城市/学历/实习时长状态。岗位没有结构化条件或个人背景没有说明时显示未知。
7. 可选填个人技能/背景后重新搜索；技能对照以岗位原文提到的有限技能词表为准，未声明不等于确实不会。学历和月份采用基础规则，不代替人工核对。
8. 导出 Excel 使用相同模式、排序和筛选。无模型时导出与页面一样降级。Excel 单元格本身有长度限制，超长原文请以数据库和详情 API 为准。

没有外站可用时，页面提供 JSON 人工导入，或 POST `/api/jobs/import`，请求体 `{"jobs":[...]}`。每条至少有 job_title、company_name、job_url（http/https），可提供 job_desc、responsibilities、requirements、location、job_type、education、source、publish_date、description_status。所有字段需为字符串，一次最多500条。只有人工确认原文完整时设 description_status=`complete`；否则自动 partial/missing。相同 URL 更新，保留其它岗位。

## 缓存和迁移

首次新结构迁移前通过 SQLite backup 备份到数据库旁的 `.backups`，使用 ADD COLUMN 和 CREATE TABLE，保留现有岗位、ID、原链接和时间；可重复启动。旧描述标记未核验，不宣称完整。岗位向量在 `job_vectors`，按岗位 ID + 模型版本/分段策略缓存，全文哈希变化时重编码，后续搜索复用缓存。首次处理大库仍较慢，当前实现适合个人小规模数据，未验证十万岗位规模。

## 验证结果

`tests/test_search.py`：9 个测试全部通过，使用临时数据库和真正 BGE CPU 编码，未用模拟模型验证语义效果。

| 检查 | 结果 |
|---|---|
| A 标题无原词、正文有原词 | 关键词命中“控制算法实习生” |
| B 标题/正文无机器人原词 | “算法实习生”的机械臂/模仿学习/VLA 正文进入语义候选 |
| C 公司名称相关但行政职责无关 | 公司不进入向量；行政未通过默认语义阈值，混合降低公司单独命中权重 |
| D 两路候选合并去重 | 关键词2条、语义2条、混合3条，无重复ID |
| E 内容缺失/语义禁用/AI失败 | 返回可用页面与关键词结果，明确未知或降级；AI 请求真实本机拒绝连接路径，无付费调用 |
| F 内容变化失效缓存 | 全文哈希和实际向量均更新 |
| G 筛选与导出 | 城市、来源、学历、类型筛选及关键词/混合 Excel 导出通过 |
| 额外 | 长描述不截断、完整内容保护、旧库迁移保留、人工导入更新、个人技能对照通过 |

构造数据（不可当作真实岗位）：

| 岗位 | 关键词命中 | 实际语义相似度 | 默认语义入选 |
|---|---|---|---|
| 控制算法实习生，正文机器人运动规划 | 是 | 0.4736 | 是 |
| 算法实习生，正文机械臂、模仿学习、VLA | 否 | 0.3886 | 是 |
| 行政实习生，构造机器人公司 | 仅公司 | 0.2381 | 否 |
| 财务实习生 | 否 | 0.1552 | 否 |
| 研发实习生，缺描述 | 否 | 不进行语义判断（早期诊断的标题向量为0.3438） | 否，正文缺失 |

阈值是少量构造样例上的最小验证，不是经过大型标注集校准的相关性准确率。原始检索输出在 `validation-output/search-results.json`；浏览器检查输出 `ui-results.json`，截图 `ui-semantic.png`。真实浏览器切换三种模式、排序、全文展开均通过，无 Vue 页面运行错误。

真实外站验证（每站1页、最多3个详情，非全量）：国家平台1条、实习僧20条，总库21条，4条包含详情。来源原始结果与链接在 `validation-output/source-results.json`。当前真实库关键词检索5条、语义4条、混合6条；17条无正文不做语义判断，原始检索记录在 `validation-output/real-search-results.json`。国家平台“机械臂操作员”属于影视设备操作，不应自动解释为算法岗位。真实采集范围不代表完整的国内实习/校招市场。

## 数据源适配与限制

| 来源 | 能力和本次限制 |
|---|---|
| 实习僧 | 列表+独立详情，动态字体解码；真实一页成功。每轮补详情50条，超限记录未访问，访问失败保留原因 |
| 国家平台 | JSON列表查询+HTML详情；真实一页成功，详情最多50条。单次地区/行业只用一个已支持参数，其余需要多次定向采集 |
| API大厂 | 已知列表 JSON 字段+公开详情页，标签/部门不是描述。列表职责/要求未核验时 partial。每公司最多30详情，需登录、返回错误或选择器失效则保留失败原因；本次未逐家公司在线验证 |
| 通用官网 | 配置 URL + 启发式选择器，无专属接口保证；每公司最多50岗位、前30详情。通用主体文本标记 partial，不能声称网址即自动适配任意网站 |
| 人工导入 | JSON 标准字段，保留原始链接，可供访问受限来源使用 |

新增来源：继承 `crawler/base_crawler.py` 的 BaseCrawler，实现 `crawl(filters=None)`，用回调输出 `job_content.normalize_job` 的统一岗位字段；明确关键词查询能力、分页、详情方法和内容完整性，在 `crawler/__init__.py` 导出，在 `app.run_crawler_task` 注册，并增加前端 crawlOptions。新增 API 公司可维护 `ApiCrawler.API_CONFIGS` 的端点、参数、字段路径、详情链接；应根据真实响应和专属详情适配补充，不仅添加 company_urls.json 网址。不能绕过登录或声称覆盖任意来源。

本次未验证：全部198公司官网和12家公司当前接口、AI服务成功调用/判断质量、大数据性能、复杂简历/多城市条件理解、录用概率。SQLite 原岗位没有清空，密钥没有创建或覆盖，构造数据只在临时库。

## 文件修改范围

- `config.py`：项目依赖/浏览器路径、可选数据库环境变量。
- `models.py`：兼容迁移/备份、统一写入、完整内容保护、职责要求查询、向量缓存表。
- `job_content.py`：HTML清洗、明确标题拆分、完整性/补抓原因统一契约。
- `search_engine.py`：真实CPU向量、全文哈希缓存、关键词/语义独立候选、融合排序、证据与条件状态。
- `ai_review.py`：显式可选AI方向判断、逐字证据校验、失败降级。
- `app.py`：三模式API/导出、扩展采集、导入、AI/config接口、爬虫失败状态。
- `crawler/base_crawler.py`：完整文本清洗、国家平台扩展查询协调。
- 四个来源爬虫：移除截断、补详情并入库、错误描述映射修正、类型未知、预算限制/原因。
- `config/query_expansions.json`：机器人扩展词。
- `static/app.js`、`templates/index.html`、`static/style.css`：模式、排序、状态、扩展词、全文/证据、背景、人工导入、可选AI按钮。
- `prepare_model.py`、`requirements-semantic.txt`、`start.ps1`：模型准备和启动。
- `tests/test_search.py`、`scripts/check_ui.py`、`scripts/check_sources.py`：可复现检查。
- `.gitignore`：本地模型、浏览器、依赖和验证输出忽略；`README.md`：新增使用文档入口。
