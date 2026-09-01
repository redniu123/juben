"""Dependency-free, escaped HTML renderer for safe Phase 5B reports."""

from __future__ import annotations

from html import escape

from diagnosis.calibration.models import CalibrationReport


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _items(values: list[str], *, empty: str = "无") -> str:
    if not values:
        return f"<li>{_text(empty)}</li>"
    return "".join(f"<li>{_text(value)}</li>" for value in values)


def render_calibration_html(report: CalibrationReport) -> str:
    """Render only the safe report model; raw observations never enter the page."""

    gate_rows = "".join(
        f"<tr><th>{_text(name)}</th><td class={'pass' if value else 'fail'}>"
        f"{'通过' if value else '未通过'}</td></tr>"
        for name, value in report.gates.model_dump(mode="python").items()
    )
    comparison_sections = []
    for comparison in report.comparisons:
        metric_rows = "".join(
            "<tr>"
            f"<td>{_text(metric.metric_id)}</td>"
            f"<td>{_text(metric.baseline_value)}</td>"
            f"<td>{_text(metric.candidate_value)}</td>"
            f"<td>{_text(metric.absolute_delta)}</td>"
            f"<td>{_text(metric.relative_delta)}</td>"
            f"<td>{_text(metric.interpretation.value)}</td>"
            f"<td>{_text(metric.inference_level.value)}</td>"
            "</tr>"
            for metric in comparison.metric_results
        )
        comparison_sections.append(
            "<section class='panel'>"
            f"<h2>{_text(comparison.comparison_id)}</h2>"
            f"<p>设计：<code>{_text(comparison.design.value)}</code>；"
            f"可比性：<strong>{_text(comparison.comparability.value)}</strong></p>"
            "<div class='columns'>"
            f"<div><h3>阻塞项</h3><ul>{_items(comparison.blockers)}</ul></div>"
            f"<div><h3>警告</h3><ul>{_items(comparison.warnings)}</ul></div>"
            "</div>"
            "<div class='table-wrap'><table><thead><tr>"
            "<th>指标</th><th>基线</th><th>候选</th><th>绝对差值</th>"
            "<th>相对差值</th><th>方向</th><th>推断等级</th>"
            f"</tr></thead><tbody>{metric_rows}</tbody></table></div>"
            "</section>"
        )

    return "".join(
        [
            "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>",
            "<meta name='viewport' content='width=device-width,initial-scale=1'>",
            "<title>Phase 5B 离线试验报告</title>",
            "<style>",
            ":root{color-scheme:light;--ink:#18201d;--muted:#5d6a64;--line:#d8e0dc;",
            "--paper:#f6f8f7;--panel:#fff;--pass:#176b47;--fail:#a13b2d}",
            "*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);",
            "font:15px/1.6 system-ui,-apple-system,'Segoe UI','Microsoft YaHei',sans-serif}",
            "main{max-width:1120px;margin:0 auto;padding:32px 20px 64px}",
            "h1,h2,h3{line-height:1.25}h1{margin-bottom:4px}h2{margin-top:0}",
            ".lede{color:var(--muted)}.panel{background:var(--panel);border:1px solid var(--line);",
            "border-radius:12px;padding:20px;margin:18px 0;box-shadow:0 4px 18px #23352b0a}",
            ".columns{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:18px}",
            "table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);",
            "padding:9px 10px;text-align:left;vertical-align:top}.table-wrap{overflow-x:auto}",
            ".pass{color:var(--pass);font-weight:700}.fail{color:var(--fail);font-weight:700}",
            "code{background:#edf2ef;padding:2px 5px;border-radius:4px}ul{padding-left:20px}",
            "</style></head><body><main>",
            "<header><h1>Phase 5B 离线试验报告</h1>",
            f"<p class='lede'>试验：{_text(report.trial_id)} · 状态："
            f"<strong>{_text(report.status.value)}</strong> · 数据类型："
            f"{_text(report.dataset_kind.value)}</p></header>",
            "<section class='panel'><h2>校准门槛</h2><table>",
            f"<tbody>{gate_rows}</tbody></table></section>",
            "<section class='panel'><div class='columns'>",
            f"<div><h2>全局阻塞项</h2><ul>{_items(report.blockers)}</ul></div>",
            f"<div><h2>解释边界</h2><ul>{_items(report.warnings)}</ul></div>",
            "</div></section>",
            *comparison_sections,
            "<footer class='lede'>本报告不包含原始账号/内容标识，不生成平台阈值、题材 Profile、",
            "产品总分或自动规则晋级。</footer></main></body></html>",
        ]
    )
