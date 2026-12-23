"""Builds preview.html from template.html with the CSS of ../../ui.html, so the mocks look like steps.lan.
Option E was built on 2026-12-23. preview.html was made from the page before that; a rebuild uses the current CSS, which no
longer has the "Now" tiles' .today rules."""
import json, pathlib, re
here = pathlib.Path(__file__).parent
ui = (here / "../../ui.html").read_text()
css = ui.split("<style>", 1)[1].split("</style>", 1)[0]
m = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*(:root \{.*?\})\s*\}", css, re.S)
dark, css = m.group(1), css.replace(m.group(0), "")
js = lambda s: json.dumps(s).replace("</", "<\\/")
out = (here / "template.html").read_text().replace("/*UICSS*/", js(css)).replace("/*DARK*/", js(dark))
(here / "preview.html").write_text(out)
