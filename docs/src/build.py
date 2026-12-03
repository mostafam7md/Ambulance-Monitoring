"""Builds docs/*.pdf from the HTML sources in docs/src/.

    pip install playwright      (once; uses Chrome or Edge if Playwright's Chromium is missing)
    python docs/src/build.py                 build every document
    python docs/src/build.py Phase1-...      build one (file name without .html)

Each HTML file names its footer text in <meta name="footer" content="...">.
"""

import re
import sys
from html import escape
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parent
OUT = SRC.parent

FOOTER = """
<div style="width:100%; font-family:'Segoe UI',Arial,sans-serif; font-size:7.5pt; color:#6b7680;
            margin:0 17mm; padding-top:4pt; border-top:1px solid #d5dce2; display:flex;
            justify-content:space-between;">
  <span>{label}</span><span>Page <span class="pageNumber"></span></span>
</div>"""


def footer_label(html: str) -> str:
    m = re.search(r'<meta name="footer" content="([^"]*)"', html)
    return m.group(1) if m else "Ambulance Patient Monitoring Backend"


def launch(pw):
    """Playwright's own Chromium if installed, else the system Chrome or Edge."""
    for channel in (None, "chrome", "msedge"):
        try:
            return pw.chromium.launch(channel=channel) if channel else pw.chromium.launch()
        except Exception:
            continue
    raise SystemExit("No Chromium found: run `python -m playwright install chromium`.")


def main(names: list[str]) -> None:
    sources = [SRC / f"{n}.html" for n in names] if names else sorted(SRC.glob("*.html"))
    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page()
        for src in sources:
            html = src.read_text(encoding="utf-8")
            page.goto(src.as_uri())
            out = OUT / f"{src.stem}.pdf"
            page.pdf(
                path=str(out), format="A4", print_background=True, prefer_css_page_size=True,
                display_header_footer=True, header_template="<span></span>",
                footer_template=FOOTER.format(label=escape(footer_label(html))),
            )
            print(f"built {out.relative_to(OUT.parent)}")
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1:])
