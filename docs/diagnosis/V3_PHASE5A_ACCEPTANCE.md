# V3 Phase 5A 案例摄入与候选学习验收

> 验收日期：2026-08-27
> 授权范围：仅 `抖音案例/案例一` 与 `抖音案例/案例二`
> 边界：只做离线案例摄入与候选学习，不做效果校准、平台连接、上传、部署、总分或题材 Profile

## 交付范围

Phase 5A 新增版本化的 `CaseCard 5A.1`、授权 loader、registry、候选学习/回归队列和稳定 JSON CLI。Case Card 覆盖 V3 第 8 节字段，并增加：

- 观察事实、案例作者主张、系统推断、未知项四类认识论归属；
- 本地 artifact 清单、字节数、SHA-256、source bundle hash 和卡片冻结 checksum；
- 精确授权根、允许操作、禁止联网/上传/公开再分发；
- 匿名化状态、内部使用限制和 intake provenance；
- 抽帧采样间隔与时间分辨率；采样证据禁止声明高于采样密度的精度；
- E1 因果阻断与自动规则晋级失败关闭。

Loader 在读取 artifact 前校验卡片 checksum 和 source bundle hash，再将相对路径解析到卡片声明的单一授权根。绝对路径、`..` 穿越、符号链接逃逸、缺失文件、大小变化和哈希变化都会失败。Registry 拒绝重复 `case_id` 和重复 source bundle，并在离线边界内报告实际 `external_api_calls`。

## 两个 Case Card

### 案例一：吸收与拒绝

吸收：

- 仅把明确列名、单表输出、语言和表外内容约束记为低证据 Prompt/格式案例；
- 候选机制只涉及结构化输出及格式校验，映射到 Phase 2 证据链、Phase 4 问题卡和现有视听可实现性 Codebook 维度；
- 所有候选保持 `case_only`。

拒绝：

- 没有原视频、采样密度、实际输出和逐帧复核时的“精确到毫秒”；
- 把“连续覆盖全片”当作已验证的完整性；
- 从提示词格式推导分析准确性、内容效果、平台因果或核心规则。

因此 `evidence_grade=E1`，Case Card 的 `rule_status=rejected_as_rule`，`performance_data=null`。

### 案例二：吸收与拒绝

吸收：

- 本地 185.086 秒原片和同步拆解表同屏的证据定位方式；
- 镜号行缩略图、接触表和局部图对结论的可回查能力；
- “画面/对白事实”和“剧作解释”分栏保存的方向；
- 抽帧证据显式记录采样间隔和时间分辨率；现有接触表为 3 秒采样，因此只支持 3 秒级粗定位；
- 映射到现有 Phase 2 证据链、Phase 4 Viewer State 时间轴/问题卡，以及 Codebook 的 Viewer State 更新和视听可实现性维度，不修改任何既有定义。

拒绝：

- 文件名中的“600万人点赞”不是后台数据，不写入 `performance_data`；
- 外星人、售卖时间、特定台词、标题和画面风格不是可迁移规则；
- 不从单案例推导效果因果、题材阈值、平台阈值或通用规则；
- 不把 3 秒缩略图采样伪装为帧级或毫秒级镜头边界。

因此 `evidence_grade=E1`，`rule_status=case_only`，`performance_data=null`。

## 候选学习与回归门槛

每个 transferable mechanism 产生稳定 ID 的学习候选和回归队列条目。候选状态只能为 `hypothesis` 或 `case_only`，回归条目只处于 `queued`。以下三道门槛在 Phase 5A 中均为未满足：

1. 人工确认；
2. 多案例普通/失败对照；
3. 经授权真实数据校准。

`promote_candidate()` 无论如何调用都会抛出 `RulePromotionBlocked`，不存在自动写入 Codebook 的路径。

## Phase 5B 数据契约与阻塞清单

`Phase5BDataContract 5B.1` 已定义指标名称和操作口径、分子分母、单位、观察窗、日期、截至日期、时区、适用账号/内容/题材/时长/流量/版本范围、授权引用、匿名化状态、来源哈希、失效条件和混杂因素。示例只处于 `definition_only`，`submission=null`，并禁止平台阈值。

Phase 5B 仍缺：

- 经明确授权、可验证且完成匿名化的真实发布数据；
- 各指标的实际平台导出口径、日期范围、截至日期和时区；
- 账号、版本、内容类型、题材、时长和流量来源的适用范围；
- 平台口径变化、删改重发等失效条件；
- 账号基线、发布时间、流量来源、封面标题、投放等混杂因素；
- 普通/失败案例对照、同账号可比版本或受控实验设计；
- 人工确认与多案例校准结果。

在这些条件满足前，不开发真实平台连接，不生成平台阈值，不创建未经校准的题材 Profile，不输出产品总分。

## 验收命令

```powershell
python -m unittest discover -s tests\unit\diagnosis -p "test_*.py" -v
python -m diagnosis.evaluation.harness tests\fixtures\diagnosis\development\minimal_v0_1.json
python -m diagnosis.evaluation.harness tests\fixtures\diagnosis\blind\frozen_v0_1.json
python -m diagnosis.mvp.pipeline tests\fixtures\diagnosis\phase2\explicit_issues_v0_1.json
python -m diagnosis.rewriting.pipeline tests\fixtures\diagnosis\phase3\constrained_rewrite_v0_1.json
python -m diagnosis.dashboard.pipeline tests\fixtures\diagnosis\phase3\constrained_rewrite_v0_1.json --evaluation-fixture tests\fixtures\diagnosis\development\minimal_v0_1.json
python -m diagnosis.case_intake.pipeline tests\fixtures\diagnosis\phase5a\cards
python -m compileall -q diagnosis tests\unit\diagnosis
git diff --check
```

测试覆盖严格 Schema、冻结哈希、source bundle、授权逃逸、重复案例/来源、artifact 篡改、E1 因果阻断、规则晋级失败关闭、两个真实授权 Case Card、3 秒采样精度、Phase 5B 契约、CLI 字节稳定性和外部调用为 0。

最终验收结果：原有 60 项测试与新增 12 项 Phase 5A 测试合计 `72 tests` 全部通过；development 与 frozen blind 两个 Harness 均退出 0、`external_api_calls=0`、证据引用完整率为 `1.0`；Phase 2、Phase 3、Phase 4、Phase 5A CLI 均退出 0，四个阶段 `external_api_calls=0`、`product_total_score=null`；Phase 5A 输出 2 个 Case Card、6 个候选与 6 个回归队列条目；`compileall` 与 `git diff --check` 通过。
