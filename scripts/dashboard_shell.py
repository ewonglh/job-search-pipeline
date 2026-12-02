"""Shared navigation and document shell for cached dashboard pages."""
import base64
import html
from pathlib import Path

from dashboard_icons import icon


_DISPLAY_FONT = Path(__file__).with_name("dashboard_assets") / "fraunces-latin-600.woff2"
_FONT_CSS = ("@font-face{font-family:Fraunces;font-weight:600;font-display:swap;"
             "src:url(data:font/woff2;base64," + base64.b64encode(_DISPLAY_FONT.read_bytes()).decode("ascii")
             + ") format('woff2');}")
_NAV_REVEAL_SCRIPT = """<script>
(() => {
  const nav = document.querySelector('.nav');
  if (!nav) return;
  const active = nav.querySelector("a[aria-current='page']");
  const updateCue = () => {
    const maxScroll = Math.max(0, nav.scrollWidth - nav.clientWidth);
    nav.dataset.overflowLeft = String(nav.scrollLeft > 1);
    nav.dataset.overflowRight = String(nav.scrollLeft < maxScroll - 1);
  };
  const reveal = () => {
    if (active) {
      const navBox = nav.getBoundingClientRect();
      const inset = 32;
      const left = navBox.left + nav.clientLeft + inset;
      const right = navBox.left + nav.clientLeft + nav.clientWidth - inset;
      const linkBox = active.getBoundingClientRect();
      if (linkBox.left < left) nav.scrollLeft += linkBox.left - left;
      else if (linkBox.right > right) nav.scrollLeft += linkBox.right - right;
    }
    updateCue();
  };
  let cueFrame = 0;
  const scheduleCue = () => {
    if (cueFrame) return;
    cueFrame = window.requestAnimationFrame(() => {
      cueFrame = 0;
      updateCue();
    });
  };
  const scheduleReveal = () => window.requestAnimationFrame(reveal);
  const openHashDisclosure = () => {
    const target = document.getElementById(location.hash.slice(1));
    if (target instanceof HTMLDetailsElement) target.open = true;
  };
  nav.addEventListener('scroll', scheduleCue, {passive: true});
  window.addEventListener('pageshow', scheduleReveal);
  window.addEventListener('popstate', scheduleReveal);
  window.addEventListener('resize', scheduleReveal, {passive: true});
  window.addEventListener('hashchange', openHashDisclosure);
  openHashDisclosure();
  scheduleReveal();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(scheduleReveal);
})();
</script>"""

PAGES = (
    ("home", "Today", "/jobs/"),
    ("applications", "Applications", "/jobs/applications/"),
    ("analytics", "Analytics", "/jobs/analytics/"),
    ("runs", "Runs", "/jobs/runs/"),
    ("tailoring", "Tailoring", "/jobs/tailoring/"),
    ("system-health", "System health", "/jobs/system-health/"),
)
PAGE_LABELS = {key: label for key, label, _path in PAGES}


def render(page, content, as_of, metadata, css, heading_override=None):
    """Wrap one page view in the common responsive shell."""
    if page not in PAGE_LABELS:
        raise ValueError("unknown dashboard page")
    label = PAGE_LABELS[page]
    links = []
    for key, nav_label, path in PAGES:
        current = " aria-current='page'" if key == page else ""
        links.append("<li><a href='{}'{}>{}<span>{}</span></a></li>".format(
            path, current, icon(key), html.escape(nav_label)))
    details = "".join("<div><dt>{}</dt><dd>{}</dd></div>".format(
        html.escape(str(name)), html.escape(str(value))) for name, value in metadata)
    visible_heading = label if heading_override is None else str(heading_override)
    heading = ("" if page == "home" or not visible_heading else
               "<h1 id='page-heading'>{}</h1>".format(html.escape(visible_heading)))
    footer = "" if page == "home" else "<footer>Read-only cached snapshot</footer>"
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<meta name='color-scheme' content='light dark'>"
            "<meta name='referrer' content='no-referrer'>"
            "<link rel='icon' href='data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 "
            "viewBox=%220 0 48 48%22%3E%3Crect width=%2248%22 height=%2248%22 rx=%228%22 fill=%22%23f4f0e6%22/%3E"
            "%3Ccircle cx=%2224%22 cy=%2224%22 r=%2213%22 fill=%22%23a52f22%22/%3E%3C/svg%3E'>"
            "<title>{} | Private jobs dashboard</title><style>{}{}</style></head><body>"
            "<a class='skip' href='#main'>Skip to dashboard content</a><div class='shell'>"
            "<header class='masthead'><div class='masthead-row'>"
            "<a class='wordmark' href='/jobs/' aria-label='Morning Edition, jobs dashboard'>Morning Edition<span>.</span></a>"
            "<details class='provenance'><summary aria-label='Snapshot provenance'>{}Snapshot</summary>"
            "<dl><div><dt>As of</dt><dd>{}</dd></div>{}</dl></details></div></header>"
            "<div class='workspace'><nav class='nav' data-overflow-left='false' "
            "data-overflow-right='true' aria-label='Dashboard pages'><ul>{}</ul></nav>"
            "<main id='main' aria-labelledby='page-heading'>{}{}</main>"
            "</div>{}"
            "</div>{}</body></html>").format(
                html.escape(visible_heading or label), _FONT_CSS, css, icon("snapshot"),
                html.escape(str(as_of)),
                details, "".join(links), heading, content, footer, _NAV_REVEAL_SCRIPT)
