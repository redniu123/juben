# Juben → AI 漫剧短视频剧本诊断平台 Baseline Audit

> 审计日期：2026-08-13
> 审计仓库：`GongLingRui/juben`
> 分支：`main`
> 提交：`a9acca62e990cc6c8f44ad4a852958577eb21cb4`
> 提交时间：2026-04-03 20:42:50 +0800
> 审计范围：Phase 0，仅检查现状，不实现 Diagnosis 功能

---

## 1. Executive Summary

### 1.1 结论

Juben **不能在当前提交上直接完成干净安装、生产构建和完整测试**，不应被视为“开箱即用的稳定底座”。

但它仍然具备可复用价值：FastAPI/React 基础框架、部分 PostgreSQL/Redis 封装、SSE 设计、Agent 调度思路、多个模型 Provider 的传输层实现，以及短剧领域 Prompt 和人物/情节点分析思路。推荐将其定位为：

> **可选择性复用的代码资产，而不是直接在原有 40+ Agent 体系中继续叠加业务。**

最终建议为 **Conditional Go（有条件继续）**：

1. 先完成一个独立的 Baseline Stabilization 变更，修复依赖、语法、启动和最小测试路径。
2. 新建独立 `diagnosis/` 领域，不把短视频诊断与改稿逻辑放入原有 `short_drama_evaluation_agent.py`。
3. 复用基础设施时逐项验收，不默认 README 中标注“✅”的能力已经可用。
4. MVP 只暴露项目、剧本上传、单集诊断、改稿和版本对比；其余 Agent 与复杂工具先从导航和路由入口降级。

### 1.2 能否直接启动

| 组件 | 状态 | 结论 |
|---|---:|---|
| 后端依赖安装 | ❌ | `requirements.txt` 至少存在两组硬依赖冲突 |
| 后端模块导入 | ❌ | 无智谱 SDK/API Key 时，导入阶段直接失败 |
| Python 静态编译 | ❌ | 4 个受版本控制的 Python 文件存在语法错误 |
| 前端依赖安装 | ⚠️ | 可安装，但 Node 版本低于部分依赖要求 |
| 前端开发服务器 | ✅ | Vite 启动成功，首页返回 HTTP 200 |
| 前端生产构建 | ❌ | TypeScript 检查出现 331 条错误 |
| 前端 Lint | ❌ | 没有 ESLint 配置文件 |
| Docker Compose 配置解析 | ✅ | 可解析，`version` 字段已过时 |
| Docker 实际启动 | 未验证 | 本机 Docker daemon 未运行 |
| pytest 全量收集 | ❌ | 97 个测试可发现，1 个测试模块收集失败 |
| 可执行单元测试子集 | ❌ | 48 passed / 19 failed / 23 errors |
| 数据库集成测试 | ❌ | 6/6 失败，mock 未拦截实际连接 |

### 1.3 是否值得基于 Juben 二开

值得，但仅建议采用“**保留仓库、隔离新领域、选择性复用**”的策略。

如果目标是最快得到单集短视频诊断 MVP，不建议先修复并保留所有 Juben 功能。更合理的顺序是：

```text
修复最小启动基线
→ 建立 diagnosis 独立领域
→ 只接入项目、脚本、AnalysisRun、SSE 和 LLM Transport
→ 新建单集诊断与改稿前端
→ 原有复杂 Agent 暂时隐藏
```

---

## 2. Runtime Status

### 2.1 Backend

#### 入口

- 主入口：`main.py`。
- FastAPI 应用在 `main.py:83` 创建。
- 路由在 `main.py:197-217` 逐个注册。
- 默认由 `python main.py` 或 `uvicorn main:app` 启动。
- `start_simple.py`、`start_enhanced.py` 和 `apis/enhanced/api_routes_enhanced.py` 还包含其他 FastAPI 入口，存在多入口漂移风险。

#### 干净安装失败

第一次按仓库说明执行：

```text
python -m venv .venv
pip install -r requirements.txt
```

在中文 Windows 默认 GBK 环境下，首先发生 UTF-8 解码失败。单次设置 `PYTHONUTF8=1` 后继续，依赖解析出现两组确定冲突：

```text
pydantic==2.5.0
→ pydantic-core==2.14.1

zhipuai==2.1.5.20250825
→ pydantic-core>=2.14.6
```

以及：

```text
langsmith==0.0.69

langchain==0.1.0
→ langsmith>=0.0.77,<0.1.0
```

因此 `requirements.txt` 不是一个可解析的锁定环境。

#### 静态语法检查失败

运行：

```text
python -m compileall -q agents apis config middleware services utils workflows main.py
```

发现 4 个语法错误：

1. `apis/agent_streaming_api.py:441`：在 f-string 表达式中直接放多行字典，形成未终止字符串。
2. `utils/event_persistence.py:252`：源码包含错误转义的 `f\"...\"`。
3. `utils/multi_level_cache.py:359`：源码包含错误转义的 `f\"\"\"...`。
4. `utils/style_library_manager.py:158`：示例文本中的双引号提前结束三引号字符串，后续在 168 行报语法错误。

#### 后端入口导入失败

即使设置 `SKIP_STARTUP_VALIDATION=1`，执行：

```text
python -c "import main"
```

仍在导入链中失败：

```text
main
→ apis
→ drama_analysis
→ agents.base_juben_agent
→ utils.zhipu_search
→ 模块级 ZhipuSearchClient()
→ 缺少 API Key 或 zhipuai SDK 时抛出异常
```

这表示一个与搜索无关的 API 服务也被智谱搜索功能在导入阶段强绑定。

#### 启动配置不一致

- `.env.example` 使用 `ZHIPU_API_KEY`。
- `utils/startup_validator.py:84` 检查 `ZHIPUAI_API_KEY`。
- `utils/zhipu_search.py:38` 又读取 `ZHIPU_API_KEY`。
- `utils/startup_validator.py:47` 强制要求 `DATABASE_URL`。
- `docker-compose.yml` 只传 `POSTGRES_HOST/PORT/DB/USER/PASSWORD`，未传 `DATABASE_URL`。
- Compose 传 `DASHSCOPE_API_KEY`，但启动校验强制检查智谱变量。

按当前文件组合，Docker 容器即使完成构建，也会在启动验证阶段失败。

### 2.2 Frontend

#### 入口与技术栈

- 入口：`frontend/src/main.tsx`。
- 应用：`frontend/src/App.tsx` 和 `frontend/src/router/index.tsx`。
- React 18、TypeScript、Vite、Zustand、XYFlow、D3、`react-force-graph-2d`。
- 项目、文件、SSE、图谱和工作流已有服务层与 Store。

#### 依赖安装

`npm install --package-lock=false --ignore-scripts` 成功，安装 810 个包。

本机 Node 为 18.16.1，但下列依赖要求至少 18.17 或 18.18：

- `@typescript-eslint/*`。
- `cheerio@1.0.0`。
- `undici@6.28.0`。

仓库 README/启动脚本只说明 Node 18+，版本约束不够精确。

#### 开发服务器

`npm run dev -- --host 127.0.0.1` 可启动：

```text
VITE v5.4.21 ready
http://127.0.0.1:5173/ → HTTP 200
```

这只能证明 Vite 开发服务可运行，不代表完整页面及 API 集成可用。

#### 生产构建

`npm run type-check` 退出码为 2，共检测到 **331 条 TypeScript 错误**。

主要类型问题包括：

- 前后端响应类型漂移。
- SSE 类型名和导出不一致。
- XYFlow 泛型升级后类型不匹配。
- 使用不存在的图组件属性。
- 使用 `lucide-react` 不存在的图标导出。
- 缺少 `@types/node`。
- 缺少 `axios` 依赖但源码导入了 axios 类型。
- 路由引用不存在的 `MemoryManagementPage` 标识符。
- 大量 `noUnusedLocals` 错误。

`npm run build` 因其第一步为 `tsc`，无法生成 `frontend/dist`。

#### Lint

`npm run lint` 直接失败：ESLint 在仓库及父目录中找不到配置文件。

### 2.3 Database

#### 已有能力

- `utils/database_client.py` 使用 `asyncpg` 连接池。
- `utils/storage_manager.py` 为会话、消息、上下文、笔记、Token 和流事件提供 PostgreSQL CRUD。
- 同时提供 `migrations/0001_init.sql` 与 Alembic 迁移 `001_initial_schema.py`。

#### 迁移现状

初始迁移包含 11 张表：

```text
user_sessions
chat_messages
context_states
notes
token_usage
stream_events
audit_logs
cache_store
workflows
workflow_versions
workflow_branches
```

缺少：

- 用户主表。
- 项目表。
- 项目文件表。
- 文件版本表。
- Agent 输出关系表。
- 外键与用户/项目级租户约束。

#### README 与实际实现差异

项目 API 使用 `utils/project_manager.py`，实际把数据保存为：

```text
projects/{project_id}/project.json
projects/{project_id}/files/*.json
```

因此 README 所描述的 PostgreSQL 存储并不覆盖项目和项目文件主流程。对于私有用户剧本、Analysis Run 恢复和版本对比，这一实现不能直接满足 MVP。

#### 数据库测试

`tests/integration/test_database_operations.py` 的 6 个测试全部失败。测试 patch 的是 `utils.database_client.fetch_one/fetch_all`，但 `storage_manager.py` 已将函数直接导入本模块，patch 没有替换实际被调用的符号，测试最终尝试连接真实数据库并重试。

### 2.4 Redis

#### 已有能力

- `utils/redis_client.py` 提供异步 Redis 客户端。
- `utils/stream_manager.py` 设计了事件缓存、心跳和断点恢复。
- `utils/stream_replay_manager.py` 保存回放状态。
- 多个模块允许 Redis 不可用时降级。

#### 当前状态

- 本机没有 `redis-server` 命令。
- Docker daemon 未运行，无法启动 Compose 中的 Redis 7。
- 未完成真实 Redis 集成验证。
- `apis/agent_streaming_api.py` 存在语法错误，因此该流式入口当前不可导入。

结论：SSE/Redis 设计值得复用，但不能把 README 中“断点续传已完成”直接视为已验收能力。

### 2.5 LLM

#### 可复用部分

`utils/llm_client.py` 已抽象以下客户端：

- DashScope。
- Zhipu。
- OpenRouter。
- OpenAI。
- OpenAI-compatible Local。
- Ollama。

这些传输层代码可以作为新 `StructuredLLMProvider` 的参考或适配对象。

#### 不可直接复用部分

- `BaseLLMClient` 只提供文本 `chat/stream_chat`，没有 `generate_structured(response_model=...)`。
- `StructuredOutputGuard` 使用普通 JSON Schema 字典和 JSON 字符串修复，不是以 Pydantic 模型为核心的强类型业务接口。
- `short_drama_evaluation_agent.py` 使用普通类 `EvaluationResult`，并在 636 行直接 `json.loads(response)`。
- `character_relationship_analyzer_agent.py` 与 `plot_points_analyzer_agent.py` 使用正则截取 JSON。
- 人物关系与情节点 Agent 分别存在 `text[:5000]` 硬截断。
- 多个工作流包含 10,000/50,000 字符截断与截断后再分析逻辑。
- `BaseJubenAgent` 超过 4,000 行，职责包括 LLM、上下文、存储、项目、计费、事件、RAG、风格等，耦合过重。

结论：保留 Provider 传输层思路，但新诊断业务必须新增强类型结构化接口和独立 Agent。

---

## 3. Architecture Reality Check

### 3.1 实际架构

```text
main.py
├── 直接导入约 20 组 API Router
├── API 导入 Agent
├── Agent 继承超大型 BaseJubenAgent
├── BaseJubenAgent 直接依赖多种存储、搜索、RAG 与模型设施
└── 部分依赖在模块导入时立即初始化
```

前端：

```text
React Router
├── 20+ 页面
├── 多个 Zustand Store
├── 多套 API/SSE 客户端
└── Chat、Graph、Workflow、OCR、Knowledge 等大量功能并列
```

### 3.2 README 与代码不一致的主要位置

1. README 宣称完整启动，但依赖无法解析。
2. README 宣称 PostgreSQL 三层存储，但项目与文件仍主要使用本地 JSON。
3. README 宣称 40+ Agent；当前 `agents/*_agent.py` 共 39 个，且部分不可导入。
4. README 宣称 SSE 断点恢复，但至少一个主要流式 API 文件有语法错误。
5. README 宣称认证完整，但项目路由使用可由客户端提供的 `user_id=default_user`，未统一绑定认证身份。
6. README 宣称 Docker 部署，但 `Dockerfile.backend` 的 pip 命令包含不存在的 `/tmp/pip` 路径。
7. README 宣称前端可构建，但当前生产构建有 331 条类型错误。

### 3.3 认证现实

- 开发环境默认 `AUTH_ENABLED=false`。
- 生产环境 `main.py` 会强制开启认证。
- Auth API 的部分端点使用 `Depends(get_current_user)`。
- Project API 多数端点直接从 Query 接收 `user_id`，默认 `default_user`。
- 因此认证身份与项目资源所有权没有形成统一的强制边界。
- `requirements.txt` 安装 `passlib[bcrypt]`，但 `utils/jwt_auth.py` 配置的实际算法是 `argon2`，依赖声明与实现不一致。

### 3.4 文件上传现实

- OCR、知识库、图谱和通用文件接口存在 `UploadFile`。
- Project 主流程的 `/juben/projects/{project_id}/files` 接口接收 JSON `content`，不是面向 TXT/MD 的统一上传管线。
- 项目文件与 Artifact 文件是两套并行概念。
- Diagnosis 应新建明确的 Script Upload 服务，避免把两套旧抽象继续混用。

---

## 4. Reusable Modules

### 4.1 可直接参考并在修复后复用

| 模块 | 复用建议 |
|---|---|
| `main.py` 的 FastAPI 装配方式 | 保留主入口，但 Diagnosis 使用独立 Router |
| `frontend/src/router` 与 Zustand 组织方式 | 新建独立 Diagnosis Feature 和 Store |
| `frontend/src/services/sseClient.ts` | 修复类型后复用断线重连思路 |
| `utils/database_client.py` | 复用 asyncpg 连接池和基础查询接口 |
| `utils/redis_client.py` | 复用客户端获取和可选降级逻辑 |
| `utils/stream_manager.py` | 复用事件格式、心跳和恢复设计 |
| `utils/llm_client.py` | 复用 Provider 传输层，外包一层强类型接口 |
| `utils/project_manager.py` | 只复用项目 UX/字段思路，不复用 JSON 持久化作为正式数据源 |
| `utils/agent_registry.py` | 可参考注册机制，新 Diagnosis Pipeline 不依赖全量 Agent Registry |
| `frontend/src/components/editor/MarkdownEditor.tsx` | 修复构建后可用于剧本编辑和证据定位 |
| `frontend/src/components/graph` | 多集人物关系阶段再评估，不进入单集 MVP |

### 4.2 可复用领域思路，不直接复用实现

- `short_drama_evaluation_agent.py`：复用爽点、短剧节奏、悬念等术语，不复用全文打分实现。
- `plot_points_analyzer_agent.py`：复用情节点识别思路，不复用 5,000 字符截断与正则 JSON。
- `character_relationship_analyzer_agent.py`：复用人物规范化和关系图思路，不进入单集首期主流程。
- `story_five_elements_agent.py`：仅用于多集 Canonical Context，非单集流量评分中心。
- `stream_manager.py`：复用协议思想，AnalysisRun 进度仍需数据库持久化。

---

## 5. Modules Requiring Refactor

### P0：进入 Diagnosis 开发前必须处理

1. `requirements.txt`：解决 Pydantic/Zhipu 和 LangChain/LangSmith 冲突。
2. `main.py`：消除导入期外部服务初始化，统一配置变量。
3. `utils/zhipu_search.py`：改成惰性初始化，可选功能不能阻塞主应用导入。
4. 4 个存在语法错误的 Python 文件。
5. `Dockerfile.backend`：修复无效 pip 命令。
6. `docker-compose.yml`：与启动验证使用相同的数据库和 LLM 配置变量。
7. 前端 TypeScript 构建基线和 ESLint 配置。
8. pytest 全量收集错误和最小单元测试路径。

### P1：Diagnosis Foundation 必须处理

1. 新建 `StructuredLLMProvider.generate_structured()`。
2. 新建 Diagnosis Pydantic Schema，不使用旧 EvaluationResult 普通类。
3. 新建 PostgreSQL Diagnosis Repository。
4. 统一认证用户与项目所有权。
5. 新建 Script Upload/Normalization，保留原文字符 Offset。
6. 新建可恢复的 AnalysisRun 状态机。
7. 将 SSE 作为进度传输，不作为任务状态唯一来源。

### P2：可以延后

- 重构所有旧 Agent。
- 修复全部旧页面。
- 统一所有 Artifact/ProjectFile 抽象。
- 图数据库、向量数据库和知识库能力。
- 复杂 Workflow、Evolution 与 A/B 平台功能。

---

## 6. Modules to Hide / Defer

MVP 导航和默认路由建议暂时隐藏：

- 短剧自动创作。
- IP/小说筛选。
- OCR/ASR。
- 百度搜索与网络搜索。
- Neo4j 图谱审查。
- Milvus/RAG 知识库。
- Prompt Evolution。
- Pipeline 管理。
- Release/Quality/Admin/Statistics 等非诊断主流程页面。
- 大量 Workflow 可视化能力。

源码暂不删除，避免扩大 Phase 1 范围。

MVP 导航只保留：

```text
项目
单集分析
改稿对比
设置
```

---

## 7. Test Results

### 7.1 Python 静态检查

```text
compileall: FAIL
4 个文件存在语法错误
```

### 7.2 pytest 收集

安装最小测试依赖后：

```text
97 tests collected
1 collection error
```

收集错误：`tests/unit/test_base_juben_agent.py` 在测试模块中把 `utils` 注入为普通模块，随后 `BaseJubenAgent` 无法导入 `utils.project_manager`。

### 7.3 单元测试子集

执行：

```text
tests/unit/test_rate_limiter.py
tests/unit/test_rbac.py
tests/unit/test_smart_config.py
tests/unit/test_api_routes.py
```

结果：

```text
48 passed
19 failed
23 errors
88 warnings
```

主要失败原因：

- Rate limiter 的 AsyncMock 使用方式与实现不匹配。
- RBAC 测试期望的 Role/Permission 与当前实现漂移。
- `smart_config.py` 缺少 `timedelta` 导入。
- 同步方法中创建协程但没有运行事件循环。
- Bool 被当作 Integer 推断。
- 临时配置文件被安全路径检查拒绝。
- API 测试导入 Agent 时触发智谱客户端模块级初始化。

### 7.4 数据库集成测试

```text
6 failed / 6 total
```

测试声称 Mock PostgreSQL，但实际发起真实连接并执行三次重试。仓库目前不存在可靠的“完全不连接外部服务”的数据库测试路径。

### 7.5 Frontend

```text
npm install      PASS with engine warnings
npm run dev      PASS, HTTP 200
npm type-check   FAIL, 331 errors
npm run build    FAIL at tsc
npm run lint     FAIL, no ESLint config
```

### 7.6 尚未完成的真实集成验证

由于 Docker daemon 未运行且后端无法完成标准依赖安装，本次无法验证：

- PostgreSQL 真实迁移与读写。
- Redis 真实缓存与 SSE 恢复。
- LLM 实际调用。
- 前后端完整登录与项目上传流程。

这些属于当前基线的失败/未就绪项，不应记为通过。

---

## 8. Dependency Risks

1. 精确固定版本之间存在不可解依赖冲突。
2. `requirements.txt` 使用较旧 FastAPI/OpenAI/LangChain 版本，同时固定了较新的 Zhipu SDK。
3. Alembic 迁移依赖 `sqlalchemy` 和 `alembic`，但二者未作为直接依赖列入 `requirements.txt`。
4. Auth 实现使用 Argon2，但 requirements 声明 bcrypt extra。
5. `faster-whisper`、Milvus、Neo4j 等重依赖被放入所有部署的统一 requirements，显著增加安装成本和冲突面。
6. 前端使用 `pnpm-lock.yaml`，启动脚本却执行 `npm install`，可重复性不足。
7. Node 只写 18+，实际部分依赖要求 18.18+。
8. `Dockerfile.backend` 当前无法安装依赖。
9. 完整 Dockerfile 会先执行前端生产构建，而当前 `tsc` 必然失败。
10. Windows UTF-8/GBK 安装问题未在启动脚本中处理。

建议拆分：

```text
requirements/base.txt
requirements/llm.txt
requirements/optional-graph.txt
requirements/optional-asr.txt
requirements/dev.txt
```

并使用一个可解析的 lock/constraints 文件。

---

## 9. Data Model Risks

### 9.1 现有风险

- Project 与 ProjectFile 不在 PostgreSQL 迁移中。
- 用户资源隔离依赖客户端传入 `user_id`。
- JSON 文件没有事务、外键、并发控制和稳定查询能力。
- 流事件、项目文件和 Agent 输出分散在多套存储抽象中。
- 缺少 AnalysisRun、PromptVersion、PipelineVersion 与 RuleConfigVersion。
- 缺少原稿/优化稿版本关系。
- 缺少证据 Offset、Beat、RetentionIssue 和 RewriteOperation。

### 9.2 Diagnosis 迁移建议

新增单独 Alembic revision，不修改初始迁移历史：

```text
002_diagnosis_foundation.py
```

建议表：

```text
diagnosis_projects
diagnosis_scripts
diagnosis_script_versions
diagnosis_segments
diagnosis_analysis_runs
diagnosis_beats
diagnosis_metrics
diagnosis_issues
diagnosis_rewrite_operations
diagnosis_feedback
```

关键设计：

- 所有结果绑定 `analysis_run_id`。
- ScriptVersion 保存原文、校验摘要、目标时长和平台参数。
- Segment 保存 `char_start/char_end` 和预计时间区间。
- Beat、Issue、RewriteOperation 使用关系表存主查询字段，另保留 `raw_result_json JSONB`。
- `pipeline_version/prompt_version/rule_config_version/model_provider/model_name` 必须持久化。
- 项目、脚本和 Run 必须有 `owner_user_id` 或明确的项目成员关联。
- `consent_for_benchmark` 默认 `false`。

---

## 10. Security / Privacy Risks

1. 开发环境默认关闭认证，全部端点可能公开。
2. Project API 允许客户端通过 Query 指定 `user_id`，存在越权风险。
3. 项目正文以明文 JSON 保存在仓库相对目录。
4. 示例项目和 Agent 输出已被提交进 Git 历史，应确认是否均为测试数据。
5. Compose 使用公开的占位数据库密码，容易被直接沿用。
6. JWT 配置、Hash 算法与 requirements 不一致。
7. 前端 `api.ts` 会把请求数据的前 200 字符打印到控制台，可能泄露剧本文本片段。
8. 旧 Agent 的日志和归档体系没有统一的“禁止记录剧本正文”策略。
9. 没有 Benchmark 授权字段和删除/导出隐私工作流。
10. 文件、Artifact、ProjectFile 多套存储并存，难以保证删除请求覆盖所有副本。

Diagnosis MVP 必须：

- 默认私有。
- 后端从认证上下文获取用户，忽略客户端伪造的 owner。
- 日志只记录 ID、长度、Hash 和状态，不记录全文。
- 错误追踪默认不附带剧本正文。
- 提供项目删除和版本删除的一致性策略。

---

## 11. Proposed Diagnosis Domain Integration

### 11.1 目标关系

```text
Juben 可复用基础设施
        │
        ▼
diagnosis 独立领域
├── Script / Segment / Beat Schema
├── 时间估算
├── Hook / Conflict / Emotion / Payoff 提取
├── 确定性指标
├── Rule Engine
├── Rewrite Planner
├── Script Rewriter
└── AnalysisRun Pipeline
        │
        ▼
Diagnosis API + 独立 Dashboard
```

### 11.2 推荐新增目录

```text
diagnosis/
├── schemas/
│   ├── script.py
│   ├── segment.py
│   ├── beat.py
│   ├── metrics.py
│   ├── issue.py
│   ├── rewrite.py
│   └── analysis_run.py
├── parsers/
├── timing/
├── extraction/
├── metrics/
├── rules/
│   └── config/default.yaml
├── rewriting/
├── pipeline/
├── repositories/
└── services/

agents/diagnosis/
├── beat_extraction_agent.py
├── retention_feature_agent.py
├── emotion_payoff_agent.py
├── cliffhanger_agent.py
├── rewrite_planner_agent.py
└── script_rewriter_agent.py

apis/diagnosis/
├── routes.py
├── schemas.py
└── dependencies.py

frontend/src/features/diagnosis/
├── api/
├── components/
├── charts/
├── pages/
├── stores/
├── types/
└── utils/

prompts/diagnosis/
tests/fixtures/diagnosis/
tests/unit/diagnosis/
tests/integration/diagnosis/
```

### 11.3 AnalysisRun 任务模型

首版不建议把任务状态只放 Redis。推荐：

```text
PostgreSQL = 状态真源
Redis = 可选队列/热点进度/事件缓存
SSE = 传输层
```

每次状态变化先写数据库，再发布 SSE。浏览器刷新后通过 GET 恢复状态。

### 11.4 现有 LLM 层是否继续使用

结论：**部分继续使用。**

保留：

- Provider 选择和模型配置思路。
- DashScope/Zhipu/OpenAI-compatible 传输客户端。
- 重试、Token 统计与流式调用的部分工具。

新增：

```python
class StructuredLLMProvider(Protocol):
    async def generate_structured(
        self,
        messages: list[dict],
        response_model: type[BaseModel],
        **kwargs,
    ) -> BaseModel:
        ...
```

禁止 Diagnosis 业务直接依赖旧 Agent 的 `json.loads(response)` 或正则抽取。

---

## 12. Phase 1 File Change Plan

### 12.1 Baseline Stabilization 先行修改

| 文件 | 修改目的 |
|---|---|
| `requirements.txt` / 新 constraints | 解决依赖冲突，拆分可选依赖 |
| `main.py` | 移除导入期外部服务副作用，注册 Diagnosis Router |
| `utils/startup_validator.py` | 统一变量名，区分必需与可选能力 |
| `utils/zhipu_search.py` | 惰性初始化，不阻塞主服务 |
| `Dockerfile.backend` | 修复 pip 命令 |
| `docker-compose.yml` | 与应用配置对齐 |
| 4 个语法错误文件 | 恢复 Python 全量编译 |
| `frontend/package.json` | 明确 Node engine，补齐缺失依赖 |
| `frontend/tsconfig.json` | 在修代码基础上恢复可构建基线 |
| 新 ESLint config | 恢复 lint |
| `tests/conftest.py` | 提供完全 Mock 的外部服务环境 |

### 12.2 Diagnosis Foundation 新增文件

第一批建议新增：

```text
diagnosis/__init__.py
diagnosis/schemas/script.py
diagnosis/schemas/segment.py
diagnosis/schemas/beat.py
diagnosis/schemas/analysis_run.py
diagnosis/repositories/script_repository.py
diagnosis/repositories/analysis_run_repository.py
diagnosis/parsers/script_parser.py
diagnosis/timing/duration_estimator.py
diagnosis/pipeline/runner.py
diagnosis/services/structured_llm_provider.py

apis/diagnosis/__init__.py
apis/diagnosis/routes.py
apis/diagnosis/schemas.py
apis/diagnosis/dependencies.py

migrations/versions/002_diagnosis_foundation.py

frontend/src/features/diagnosis/types/index.ts
frontend/src/features/diagnosis/api/diagnosisApi.ts
frontend/src/features/diagnosis/stores/diagnosisStore.ts
frontend/src/features/diagnosis/pages/DiagnosisProjectPage.tsx

tests/unit/diagnosis/test_script_parser.py
tests/unit/diagnosis/test_duration_estimator.py
tests/unit/diagnosis/test_analysis_run_state.py
tests/integration/diagnosis/test_mock_pipeline.py
```

### 12.3 Phase 1 验收门槛

进入真正的短视频规则与改稿 Agent 前，至少满足：

- Python 全量 `compileall` 通过。
- 后端可在无真实 LLM Key 的 Mock 模式导入并启动。
- 前端生产构建通过。
- Diagnosis 单元测试通过。
- PostgreSQL 迁移可升级与回滚。
- Create Project → Upload Script → Segment → Create Mock Run → Query Mock Report 可闭环。

---

## 13. Top 10 Engineering Risks

按优先级排序：

1. **依赖不可解析**：干净环境无法安装后端。
2. **源码不可全量编译**：4 个 Python 语法错误。
3. **模块导入即初始化外部服务**：无智谱 SDK/Key 时主应用不可导入。
4. **前端不可生产构建**：331 条 TypeScript 错误。
5. **项目与剧本不在数据库主模型中**：实际依赖本地 JSON。
6. **认证与资源所有权脱节**：Query `user_id` 可绕过统一身份边界。
7. **结构化输出不够强类型**：旧 Agent 依赖 JSON 字符串、正则和自由文本。
8. **长文本硬截断**：会丢失多集和长单集中的关键证据。
9. **测试不能隔离外部依赖**：Mock 路径错误、导入副作用导致大量错误。
10. **功能面过宽且耦合**：40+ Agent、图谱、ASR、搜索、RAG 共同扩大启动和维护风险。

---

## 14. Go / No-Go Recommendation

### 推荐：Conditional Go

继续基于 Juben 二开是可行的，但应满足以下决策：

1. 不以“修好全部 Juben”为前置目标。
2. 先做最小 Baseline Stabilization。
3. Diagnosis 领域、表、API、Prompt、规则和前端 Feature 全部独立。
4. 原有 Agent 只作为知识与代码参考，逐个引入。
5. 单集短视频诊断与改稿闭环优先于全剧、图谱、Benchmark 和生成能力。

### 最终回答

```text
1. 仓库能否直接启动：不能。
2. 哪些模块可直接复用：FastAPI/React 框架、部分 DB/Redis/SSE/LLM Transport。
3. 哪些模块需要重构：依赖、启动、结构化 LLM、项目持久化、认证、测试、前端构建。
4. 哪些模块建议隐藏：创作、搜索、OCR/ASR、图谱、RAG、Evolution、复杂 Workflow。
5. 最严重风险：见 Top 10。
6. Phase 1 文件清单：见第 12 节。
7. 推荐新增目录：见第 11.2 节。
8. 数据库迁移：新增独立 002 Diagnosis 迁移，不修改 001 历史。
9. 是否继续现有 LLM 层：保留 Transport，重做 Structured Provider 和业务 Schema。
10. 是否值得继续：值得，但只能选择性复用，不能在现状上直接堆功能。
```

Phase 0 至此完成。按规格要求，停止在 Audit，不自动进入 Phase 1。
