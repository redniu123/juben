# V3 Phase 5B 真实数据试验基础设施验收

> 验收日期：2026-09-01
> 当前结果边界：代码和合成契约测试已完成；尚未收到用户真实发布数据，因此没有真实校准结论
> 隔离边界：只读取明确指定的本地授权目录，不连接抖音、模型供应商或其他平台，不上传数据

## 1. 交付目标

本阶段把 Phase 5A 的 `definition_only` 数据合同推进为可供真实数据试验的 `Phase5BTrial 5B.2`。完成的不是“凭样例给出效果分数”，而是以下可复核闭环：

```text
授权本地数据 + 草稿清单
        ↓
本地文件范围、大小、SHA-256 与 CSV 指标行核对
        ↓
冻结的 5B.2 试验清单与内容 checksum
        ↓
版本可比性、混杂因素和控制样本门槛审计
        ↓
描述性差值、比例指标 Wilson 95% 区间和解释边界
        ↓
安全 JSON / HTML 报告 + 可选的不可变 SQLite 留档
```

没有真实数据时，合成样本只能得到 `contract_validation_only`；它不能产生平台阈值、题材 Profile、产品总分或规则晋级。

## 2. 冻结数据合同

`Phase5BTrial 5B.2` 严格禁止未知字段，并要求：

- 数据类型明确区分 `synthetic_contract_fixture` 与 `authorized_real_outcomes`；
- 授权引用同时允许本地离线校准和内部试验报告，外部联网、上传和公开再分发固定为禁止；
- 真实结果必须完成匿名化，账号和内容只允许满足格式约束的假名 ID；
- 指标保存名称、操作定义、分子/分母定义、单位、方向、观察窗、失效条件、混杂因素和禁止推断；
- 每个发布观察保存版本角色、日期、截至日期、时区、内容类型、题材、时长、流量来源、投放状态和已知混杂因素；
- 比较方案保存基线/候选、设计类型、是否事前声明、匹配维度、最大发布日期间隔、指标和未解决混杂因素；已处理混杂因素必须另存处理方法与证据引用；
- 普通表现与失败表现控制样本使用独立角色保存，不能伪装为候选版本；
- 人工确认必须有评审人、带时区时间和理由；未确认时不得冒充已经验收；
- 来源文件保存相对路径、类型、字节数和 SHA-256；绝对路径、`..` 穿越和授权根逃逸会失败；
- source bundle hash 和整份 manifest checksum 冻结后，内容变化会被拒绝。

## 3. 指标 CSV 的可追溯格式

`metric_export_csv` 使用 UTF-8 CSV，表头必须精确为：

```csv
observation_id,metric_id,value,sample_size,numerator,denominator
```

每个清单指标值必须声明 `source_artifact_id` 和从 2 开始的 `source_row`。冻结工具与正式运行都会逐行核对：

- `observation_id`；
- `metric_id`；
- `value`；
- `sample_size`；
- `numerator` 与 `denominator`。

比例指标必须提供分子和分母，`sample_size` 必须等于分母，`value` 必须与分子/分母完全一致。平均值或计数可以留空分子分母，但仍需样本量。CSV 中存在未引用数据行、清单引用不存在的行、抄错数值或列名变化都会失败关闭。

因此，本阶段验证的不只是“文件哈希没有变”，还验证“报告使用的每个数值确实来自声明的 CSV 行”。

## 4. 可比性与解释边界

`matched_version` 默认要求预声明并实际匹配：

- 同一匿名账号；
- 同一内容类型；
- 同一题材；
- 时长差不超过 10%；
- 同一流量来源；
- 同一投放状态；
- 发布日期差不超过比较方案声明的上限。

任一预声明维度不一致会把比较标记为 `blocked`，该比较的指标方向统一为 `not_interpretable`。已知混杂因素不能从比较方案中省略；它必须进入未解决列表，或进入带方法和证据引用的已处理列表。仍未解决的混杂因素会把比较标为 `limited`。

输出支持：

- 基线值、候选值；
- 绝对差值；
- 基线不为零时的相对差值；
- 比例指标各自的 Wilson 95% 区间；
- `improved / worsened / unchanged / guardrail_review / not_interpretable`；
- `descriptive_only` 或严格受控设计下的 `controlled_association`。

`controlled_association` 仍不等于系统自动宣布因果。报告固定提示：没有满足设计和人工复核门槛时，不得解释为改稿导致平台效果变化。

## 5. 全局门槛和报告状态

报告逐项显示：

1. 是否为经授权的真实数据；
2. 是否完成匿名化；
3. 来源 artifact 是否完成字节数、哈希和 CSV 行核对；
4. 是否存在通过审计的可比版本；
5. 是否有普通表现控制；
6. 是否有失败表现控制；
7. 是否至少有两个独立案例比较；
8. 是否有可归属的人工确认。

状态含义：

- `contract_validation_only`：合成数据，只验证合同和管线；
- `blocked`：真实数据授权、匿名化或版本可比性失败；
- `descriptive_only`：可以描述观察差异，但校准门槛未全部满足；
- `human_review_ready`：来源、可比性、控制样本、多案例和人工确认门槛均满足，可进入受控人工校准评审。

无论状态如何，`automatic_rule_promotion_allowed=false`、`product_total_score=null`、`platform_thresholds=[]`、`genre_profile_updates=[]`。

## 6. 本地不可变留档

可选的 `CalibrationRepository` 使用 SQLite 保存冻结 manifest 和安全报告：

- 相同 `trial_id` 与相同内容重复保存是幂等的；
- 相同 `trial_id` 如果内容 checksum 不同则抛出 `TrialConflict`；
- 报告必须引用已经保存的同一输入 checksum；
- 已存在的报告不能被不同内容静默覆盖；
- 重新打开数据库后可以完整验证回读为严格模型。

真实 manifest 含有匿名后的观测和指标明细，因此没有在无认证 FastAPI 上新增公开提交或读取端点。SQLite 只作为用户明确指定的本地文件使用。

## 7. 安全报告

JSON 与 HTML 只输出试验编号、门槛、比较编号、指标差值、区间、阻塞项和解释边界，不输出匿名账号 ID、匿名内容 ID、来源路径或原始 manifest。HTML 对所有来自输入的文本做转义，测试覆盖脚本注入字符串。

## 8. 真实数据到达后的执行步骤

用户提供真实数据后，应先确认授权范围和允许字段，再建立一个只包含该次试验资料的本地目录。建议目录至少包含：

```text
phase5b_trial/
├─ metric_export.csv
├─ supporting_export_or_notes.*
└─ phase5b_trial_draft.json
```

准备并冻结：

```powershell
python -m diagnosis.calibration.prepare `
  phase5b_trial\phase5b_trial_draft.json `
  --source-root phase5b_trial > phase5b_trial_frozen.json
```

生成 JSON 报告并留档：

```powershell
python -m diagnosis.calibration.pipeline `
  phase5b_trial_frozen.json `
  --source-root phase5b_trial `
  --database phase5b_trials.sqlite3 > phase5b_report.json
```

生成人工可读 HTML：

```powershell
python -m diagnosis.calibration.pipeline `
  phase5b_trial_frozen.json `
  --source-root phase5b_trial `
  --format html > phase5b_report.html
```

## 9. 验收命令与当前证据

```powershell
python -m unittest tests.unit.diagnosis.test_calibration -v
python -m unittest discover -s tests\unit\diagnosis -p "test_*.py" -v
python -m compileall -q diagnosis tests\unit\diagnosis
git diff --check
```

Phase 5B 测试覆盖严格 Schema、授权/匿名化、分子分母一致、引用和角色、已知混杂因素遗漏、授权根和 artifact 篡改、CSV 行级核对、合成数据阻断、范围不匹配、门槛报告、HTML 转义、CLI 字节稳定、零外部调用、SQLite 重启回读、trial 冲突和报告 checksum 绑定。

最终隔离回归结果为 `124 tests` 全部通过；`compileall`、`git diff --check` 和受保护旧主链路变更审计通过。

当前没有用户真实数据，所以本验收只证明试验基础设施可以安全接收、冻结、核对、比较和报告数据；它不证明任何改稿方法已经提升留存、完播、观看时长或目标行为。
