"""
HTML Dashboard Exporter for SCVA.
Includes defensive fallback generator if Jinja2 templates are missing.
"""
from __future__ import annotations

import html as html_lib
from pathlib import Path
from ..models.report import FinalReport


DEFAULT_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>SCVA Citation Verification Audit Dashboard</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 20px; background: #0F172A; color: #F8FAFC; }}
.header {{ border-bottom: 2px solid #1E293B; padding-bottom: 15px; margin-bottom: 20px; }}
h1 {{ color: #38BDF8; margin: 0 0 10px 0; }}
.score-card {{ background: #1E293B; border-radius: 8px; padding: 15px; margin-bottom: 20px; display: inline-block; min-width: 200px; margin-right: 15px; }}
.score-val {{ font-size: 24pt; font-weight: bold; color: #4ADE80; }}
table {{ width: 100%; border-collapse: collapse; margin-top: 15px; background: #1E293B; border-radius: 8px; overflow: hidden; }}
th {{ background: #334155; text-align: left; padding: 10px; font-size: 9pt; text-transform: uppercase; }}
td {{ padding: 10px; border-top: 1px solid #334155; font-size: 9.5pt; }}
.badge-ok {{ background: #166534; color: #4ADE80; padding: 3px 8px; border-radius: 4px; font-size: 8pt; }}
.badge-err {{ background: #991B1B; color: #FCA5A5; padding: 3px 8px; border-radius: 4px; font-size: 8pt; }}
.warning {{ background: #78350F; color: #FDE68A; border-radius: 8px; padding: 10px 15px; margin-bottom: 15px; }}
</style>
</head>
<body>
<div class="header">
  <h1>SCVA Scientific Citation Verification Audit</h1>
  <div>Run ID: <code>{run_id}</code> | Manuscript: <code>{tex}</code> | Bibliography: <code>{bib}</code></div>
</div>

{warnings}
<div class="score-card">
  <div>Publication Readiness</div>
  <div class="score-val">{pub_score}%</div>
</div>

<div class="score-card">
  <div>Bibliography Quality</div>
  <div class="score-val">{bib_score}%</div>
</div>

<h2>Citation Audit Summary</h2>
<table>
  <thead>
    <tr>
      <th>Citation Key</th>
      <th>Title</th>
      <th>Status</th>
      <th>Confidence</th>
    </tr>
  </thead>
  <tbody>
    {rows}
  </tbody>
</table>
</body>
</html>
"""


def generate_html_report(report: FinalReport, output_path: Path) -> Path:
    """Generate HTML dashboard report artifact with defensive fallback."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        from jinja2 import Environment, FileSystemLoader
        # scva/templates ships inside the wheel; ../../templates is the old source-tree location.
        for template_dir in (Path(__file__).parent.parent / "templates", Path(__file__).parent.parent.parent / "templates"):
            if (template_dir / "report.html").exists():
                env = Environment(loader=FileSystemLoader(str(template_dir)), autoescape=True)
                rendered = env.get_template("report.html").render(report=report)
                output_path.write_text(rendered, encoding="utf-8")
                return output_path
    except Exception:
        pass

    # Defensive Pure Python HTML Fallback
    rows = []
    for entry in report.entries:
        status_cls = "badge-ok" if entry.overall_status() == "OK" else "badge-err"
        r_str = f"<tr><td><code>{html_lib.escape(entry.key)}</code></td><td>{html_lib.escape(entry.title)}</td><td><span class=\"{status_cls}\">{entry.overall_status()}</span></td><td>{entry.confidence.label()}</td></tr>"
        rows.append(r_str)

    html_content = DEFAULT_HTML_TEMPLATE.format(
        run_id=report.run_id,
        tex=html_lib.escape(report.input_tex),
        bib=html_lib.escape(report.input_bib),
        pub_score=round(report.summary.publication_readiness_score * 100, 1),
        bib_score=round(report.summary.bibliography_quality_score * 100, 1),
        rows="\n".join(rows),
        warnings="\n".join(f'<div class="warning">{html_lib.escape(w)}</div>' for w in report.warnings),
    )

    output_path.write_text(html_content, encoding="utf-8")
    return output_path
