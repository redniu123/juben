"""Dependency-free, self-contained HTML renderer for Phase 4 snapshots."""

from __future__ import annotations

from html import escape

from diagnosis.dashboard.models import DashboardSnapshot


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _items(values: list[object], *, empty: str = "无") -> str:
    if not values:
        return f'<span class="muted">{_text(empty)}</span>'
    return "<ul>" + "".join(f"<li>{_text(value)}</li>" for value in values) + "</ul>"


def render_dashboard_html(snapshot: DashboardSnapshot) -> str:
    """Render a safe, standalone dashboard; all domain content is escaped."""
    timeline = "".join(
        (
            '<article class="timeline-card">'
            f'<div class="eyebrow">Beat {_text(point.order + 1)} · {_text(point.beat_id)}</div>'
            f'<h3>{_text(point.summary or "未命名 Beat")}</h3>'
            f'<p><strong>时间：</strong>{_text(point.timing_range_sec or "未知")} '
            f'<span class="tag">{_text(point.timing_confidence or "unknown")}</span></p>'
            f'<p><strong>变化：</strong>{_text(" / ".join(point.changed_dimensions))}</p>'
            f'<p><strong>开放问题：</strong>{_text("；".join(point.exit_state.open_questions) or "无")}</p>'
            f'<p><strong>观众预期：</strong>{_text("；".join(point.exit_state.expects) or "无")}</p>'
            "</article>"
        )
        for point in snapshot.viewer_state_timeline
    )
    issues = "".join(
        (
            '<article class="issue-card">'
            f'<div class="eyebrow">{_text(card.rule_id)}</div>'
            f'<h3>{_text(card.risk_label)} <span class="tag status-{_text(card.status.value)}">'
            f'{_text(card.status.value)}</span></h3>'
            f'<p>{_text(card.risk_hypothesis)}</p>'
            f'<p><strong>区间：</strong>{_text(card.timing_range_sec or "未知")} · '
            f'<strong>置信度：</strong>{_text(card.confidence.value)}</p>'
            f'<details><summary>证据与替代解释</summary>'
            f'<p><strong>Segment：</strong>{_text(", ".join(card.evidence_segment_ids) or "无")}</p>'
            f'<p><strong>Beat：</strong>{_text(", ".join(card.evidence_beat_ids) or "无")}</p>'
            f'{_items(card.alternative_explanations)}</details>'
            "</article>"
        )
        for card in snapshot.issue_cards
    )
    evaluation_rows = "".join(
        (
            "<tr>"
            f"<td>{_text(card.model_version)}</td>"
            f"<td>{_text(card.fixture_version)}</td>"
            f"<td>{_text(card.split)}</td>"
            f"<td>{_text(card.case_count)}</td>"
            f'<td><span class="tag experimental">{_text(card.maturity)}</span></td>'
            f"<td>{_text(card.metrics.get('segment_type_accuracy'))}</td>"
            f"<td>{_text(card.metrics.get('evidence_reference_integrity'))}</td>"
            f"<td>{_text(card.metrics.get('annotator_disagreement_rate'))}</td>"
            "</tr>"
        )
        for card in snapshot.evaluation_cards
    ) or '<tr><td colspan="8" class="muted">尚无评测输入</td></tr>'
    feedback_rows = "".join(
        (
            "<tr>"
            f"<td>{_text(candidate_id)}</td>"
            f"<td>{_text(entry.decision.value)}</td>"
            f"<td>{_text(entry.reason)}</td>"
            f"<td>{_text(entry.revision)}</td>"
            "</tr>"
        )
        for candidate_id, entry in snapshot.feedback.latest_by_candidate.items()
    ) or '<tr><td colspan="4" class="muted">尚无人工反馈</td></tr>'
    regression_rows = "".join(
        (
            "<tr>"
            f"<td>{_text(sample.sample_key)}</td>"
            f"<td>{_text(sample.status.value)}</td>"
            f"<td>{_text(sample.reason)}</td>"
            f"<td>{_text(sample.revision)}</td>"
            "</tr>"
        )
        for sample in snapshot.regression_samples
    ) or '<tr><td colspan="4" class="muted">尚无回归样本</td></tr>'
    warnings = "".join(f"<li>{_text(warning)}</li>" for warning in snapshot.warnings)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Diagnosis V3 Phase 4 Dashboard</title>
  <style>
    :root {{ color-scheme: dark; --bg:#111315; --panel:#1a1e21; --line:#30363b; --text:#f2f4f5; --muted:#a8b0b5; --accent:#e8b45b; --risk:#ef7d70; --ok:#75c69a; }}
    * {{ box-sizing:border-box; }} body {{ margin:0; background:var(--bg); color:var(--text); font:15px/1.6 system-ui,"Microsoft YaHei",sans-serif; }}
    main {{ width:min(1180px,92vw); margin:0 auto; padding:42px 0 72px; }} h1,h2,h3 {{ line-height:1.25; }} h1 {{ font-size:clamp(2rem,5vw,4.6rem); margin:.1em 0; letter-spacing:-.04em; }}
    h2 {{ margin:52px 0 18px; font-size:1.55rem; }} h3 {{ margin:.35rem 0 .7rem; }} .hero {{ border-bottom:1px solid var(--line); padding-bottom:28px; }}
    .eyebrow {{ color:var(--accent); text-transform:uppercase; letter-spacing:.09em; font-size:.78rem; font-weight:700; }} .muted {{ color:var(--muted); }}
    .summary {{ display:grid; grid-template-columns:repeat(3,1fr); gap:12px; margin-top:22px; }} .metric {{ background:var(--panel); border:1px solid var(--line); padding:18px; border-radius:12px; }}
    .metric strong {{ display:block; font-size:1.8rem; }} .grid {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px; }}
    .timeline-card,.issue-card {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:18px; }} .issue-card {{ border-left:4px solid var(--risk); }}
    .tag {{ display:inline-block; padding:1px 8px; border:1px solid var(--line); border-radius:999px; color:var(--muted); font-size:.76rem; }} .experimental {{ color:var(--accent); border-color:var(--accent); }}
    .status-consensus {{ color:var(--ok); }} .status-disagreement,.status-unresolved {{ color:var(--risk); }} table {{ width:100%; border-collapse:collapse; background:var(--panel); }}
    th,td {{ padding:11px 12px; border:1px solid var(--line); text-align:left; vertical-align:top; }} th {{ color:var(--muted); font-size:.78rem; text-transform:uppercase; }}
    details {{ border-top:1px solid var(--line); padding-top:10px; }} summary {{ cursor:pointer; color:var(--accent); }} .warning {{ border:1px solid #5a4930; background:#251f16; padding:14px 18px; border-radius:12px; }}
    @media (max-width:760px) {{ .grid,.summary {{ grid-template-columns:1fr; }} table {{ display:block; overflow:auto; }} }}
  </style>
</head>
<body><main>
  <header class="hero">
    <div class="eyebrow">V3 · Phase 4 · evidence-first</div>
    <h1>剧本诊断与改稿看板</h1>
    <p class="muted">来源校验 {_text(snapshot.source_document_checksum[:16])}… · 所有风险与评测均保留证据边界，不生成总分。</p>
    <div class="summary">
      <div class="metric"><span class="muted">问题卡</span><strong>{_text(len(snapshot.issue_cards))}</strong></div>
      <div class="metric"><span class="muted">合格候选</span><strong>{_text(snapshot.eligible_candidate_count)} / {_text(snapshot.candidate_count)}</strong></div>
      <div class="metric"><span class="muted">人工反馈事件</span><strong>{_text(snapshot.feedback.total_events)}</strong></div>
    </div>
  </header>
  <section><h2>Viewer State 时间轴</h2><div class="grid">{timeline}</div></section>
  <section><h2>证据、风险与分歧</h2><div class="grid">{issues}</div></section>
  <section><h2>模型版本评测</h2><table><thead><tr><th>版本</th><th>Fixture</th><th>Split</th><th>案例数</th><th>成熟度</th><th>Segment</th><th>证据完整</th><th>标注分歧</th></tr></thead><tbody>{evaluation_rows}</tbody></table></section>
  <section><h2>反馈与回归样本</h2><h3>最新候选决策</h3><table><thead><tr><th>候选</th><th>决定</th><th>原因</th><th>修订</th></tr></thead><tbody>{feedback_rows}</tbody></table>
  <h3>回归队列</h3><table><thead><tr><th>样本</th><th>状态</th><th>原因</th><th>修订</th></tr></thead><tbody>{regression_rows}</tbody></table></section>
  <section><h2>证据边界</h2><div class="warning"><ul>{warnings}</ul></div></section>
</main></body></html>"""
