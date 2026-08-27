# V3 Phase 3 / Phase 4 阶段验收

> 验收日期：2026-08-27
> 范围：隔离的 `diagnosis/` 领域、对应 fixture 与单元测试
> 边界：未修改旧 Juben 主链路，未连接真实模型、业务数据或部署服务

## Phase 3：受约束的改稿闭环

已实现并验收：

- 正典锁、风格锁必须由明确的人工 provenance 确认；
- 保守、平衡、强刺激、保持原稿四类候选；
- 所有新增事实带来源与父修订标记；
- 人物、必留事件/台词、禁用表达、刺激上限和人物知识连续性检查；
- 任何阻断型违规均使候选失去比较资格；
- 以单一维度进行匿名 A/B 比较，并交换 A/B 顺序复评；
- 生成与比较上下文隔离，不输出改后总分；
- 人工接受/拒绝、原因、版本历史和并发修订冲突。

CLI 示例输入产生 4 个候选，其中 3 个合格、1 个因未锁人物、刺激上限和知识连续性违规被阻断；合格候选按 6 个维度产生 12 组双向比较，外部调用为 0。

## Phase 4：Dashboard 与效果看板读模型

已实现并验收：

- Viewer State 时间轴，保留 Beat 顺序、时间范围、置信度和状态变化；
- 问题卡显示共识/分歧、证据、未校准风险区间和替代解释；
- 专家标注 fixture 与模型版本评测卡；
- 开发集或未冻结评测明确标为 `experimental`，不得解释为上线效果；
- 候选反馈按最新修订聚合，同时保留总事件数；
- 被拒候选可进入带版本与 provenance 的回归样本队列；
- 可将同一份已校验快照渲染为自包含、响应式且默认转义内容的 HTML 看板；
- Dashboard 输出保持 `product_total_score = null`。

Phase 4 当前交付是稳定 JSON 读模型、CLI 和自包含 HTML 看板，不接入旧前端。基线审计已确认旧前端生产构建存在大量既有 TypeScript 错误；本阶段不借机扩大范围修复旧系统。

## 验收命令

最终验收结果：`60 tests` 全部通过，`compileall` 通过；Phase 2、Phase 3、Phase 4 CLI 均返回退出码 0，HTML 看板渲染烟测通过，三个阶段的 `external_api_calls` 均为 0，且均未产生产品总分。

```powershell
python -m unittest discover -s tests\unit\diagnosis -p "test_*.py" -v
python -m compileall -q diagnosis tests\unit\diagnosis
python -m diagnosis.rewriting.pipeline tests\fixtures\diagnosis\phase3\constrained_rewrite_v0_1.json
python -m diagnosis.dashboard.pipeline tests\fixtures\diagnosis\phase3\constrained_rewrite_v0_1.json --evaluation-fixture tests\fixtures\diagnosis\development\minimal_v0_1.json
```

## 停止点

下一阶段 Phase 5 要求导入真实抖音案例、形成题材 Profile，并在授权后接入真实发布结果。它已经触发“需要真实业务数据”的停止条件，因此本次不读取或导入工作区中的案例目录，不连接平台数据，也不推断任何业务阈值。
