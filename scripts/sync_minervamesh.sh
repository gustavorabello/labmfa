#!/usr/bin/env bash
# Sync content/minervamesh/app with a tagged release of lgsfarias/minervamesh.
# Usage: scripts/sync_minervamesh.sh v1.0.0
set -euo pipefail

TAG="${1:?usage: $0 <tag>}"
REPO="lgsfarias/minervamesh"
BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$BASE_DIR/content/education/minervamesh/app"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Downloading $REPO@$TAG..."
mkdir -p "$TMP/src" "$TMP/app"
curl -fsSL "https://github.com/$REPO/archive/refs/tags/$TAG.tar.gz" | tar -xz --strip-components=1 -C "$TMP/src"

# Only what the browser needs; build files and docs stay out.
cp "$TMP/src/index.html" "$TMP/src/favicon.ico" "$TMP/src/LICENSE" "$TMP/app/"
cp -R "$TMP/src/assets" "$TMP/src/simulations" "$TMP/app/"
rm -f "$TMP/app/assets/tailwind.src.css"
# Embedded mode (MinervaMesh >= v1.2.0): hides the platform header; the site's theme wraps the pages.
# The value "href|Name" (>= v1.2.3) adds a link back to the site's MinervaMesh page to the toolbar.
find "$TMP/app" -name index.html -exec sed -i '' 's#<body #<body data-mm-embedded="/education/minervamesh/|LabMFA" #' {} +
find "$TMP/app" -name '.DS_Store' -delete
printf '%s\n' "$TAG" > "$TMP/app/VERSION"

if [[ -f "$DEST/assets/quad5-nodes.svg" ]]; then
  cp "$DEST/assets/quad5-nodes.svg" "$TMP/app/assets/"
fi

# The local vorticity page, its inputs and solver use the same airfoil generator
# as Quad5. Keep this module together when updating the other upstream modules.
FLOW=simulations/mef/escoamento-fluido-2d
cp "$DEST/$FLOW/"{airfoil.py,obstacle_mesh.py} "$TMP/app/$FLOW/"
cp "$DEST/$FLOW/navier-stokes/"{index.html,simulation.py,config.toml,i18n.en.json,i18n.pt.json} "$TMP/app/$FLOW/navier-stokes/"

# LabMFA ships both planar Quad5 solvers alongside the upstream simulations.
# Each local entry goes at the front of the catalog if absent from the release.
for module in navier-stokes-quad5 escoamento-bifasico; do
  MODULE="simulations/mef/escoamento-fluido-2d/$module"
  [[ -d "$DEST/$MODULE" && ! -d "$TMP/app/$MODULE" ]] || continue
  mkdir -p "$TMP/app/$(dirname "$MODULE")"
  cp -R "$DEST/$MODULE" "$TMP/app/$MODULE"
  cp "$DEST/$(dirname "$MODULE")/quad5_plot.py" "$TMP/app/$(dirname "$MODULE")/"
  cp "$DEST/assets/thumbs/$module"{.png,-{1,2,3}.webp} "$TMP/app/assets/thumbs/"
  python3 - "$DEST" "$TMP/app" "$module" <<'PY'
import json
import re
import sys
from html import escape
from pathlib import Path

local, fresh = map(Path, sys.argv[1:3])
module = sys.argv[3]
catalog = Path("assets/menu.json")
local_items = json.loads((local/catalog).read_text())["modules"]
entry = next(item for item in local_items if item["id"] == module)
menu = (fresh/catalog).read_text()
items = json.loads(menu)["modules"]
if any(item["id"] == module for item in items):
    raise ValueError(f"Conflicting upstream catalog entry for {module}")
# Keep the layout of the other entries in the downloaded catalog.
card = json.dumps(entry, ensure_ascii=False).replace(', "thumbs":', ',\n     "thumbs":')
menu, count = re.subn(r'("modules"\s*:\s*\[)', lambda m: m[0]+'\n    '+card+',', menu, count=1)
if not count or json.loads(menu)["modules"][0] != entry:
    raise ValueError(f"Could not register {module} in the downloaded catalog")
(fresh/catalog).write_text(menu)
items.insert(0, entry)

html = (fresh/"index.html").read_text()
for lang in ("en", "pt"):
    path = Path(f"assets/i18n/common.{lang}.json")
    labels = json.loads((fresh/path).read_text())
    custom = json.loads((local/path).read_text())
    for suffix in ("title", "desc"):
        key = f"menu.{module}.{suffix}"
        labels[key] = custom[key]
    # The upstream v1.2 menu mentions ten cases in its introduction.
    lead = labels["menu.hero.lead"]
    if lead.startswith(("Ten finite-difference", "Dez casos de")):
        neutral = lead.split(" ", 1)[1]
        labels["menu.hero.lead"] = neutral[0].upper() + neutral[1:]
    if lang == "pt":
        html = html.replace(lead, labels["menu.hero.lead"])
        href, title = escape(entry["path"], quote=True), escape(labels[f"menu.{module}.title"])
        html = re.sub(r"(<noscript>\s*<ul\b[^>]*>)", lambda m: m[0]+f'\n        <li><a href="{href}">{title} (MEF)</a></li>', html, count=1)
    (fresh/path).write_text(json.dumps(labels, ensure_ascii=False, indent=2)+"\n")

for method in ("all", "fem", "fdm"):
    n = sum(method == "all" or item["method"] == method for item in items)
    pattern = rf'(data-method="{method}"[^\n]*?class="mm-chip-n">)\d+'
    html = re.sub(pattern, lambda m: m[1]+str(n), html)
(fresh/"index.html").write_text(html)
PY
done

# Retain local descriptions and profile credits when refreshing upstream pages.
python3 - "$DEST" "$TMP/app" <<'PY'
import json
import re
import shutil
import sys
from pathlib import Path

local, fresh = map(Path, sys.argv[1:3])
# Only the marked element section belongs to LabMFA in the upstream modules.
# Leave the equations, method descriptions and other upstream content in place.
element = re.compile(r'^[ \t]*<section data-mm-fem-element>.*?</section>\n', re.M | re.S)
method = re.compile(r'^[ \t]*<section>\s*<h4\b[^>]*data-i18n="section\.method"', re.M)
for item in json.loads((fresh/"assets/menu.json").read_text())["modules"]:
    page = Path(item["path"])
    if item["method"] != "fem" or not (local/page).is_file():
        continue
    block = element.search((local/page).read_text())
    if block is None:
        continue
    html = (fresh/page).read_text()
    existing = element.search(html)
    if existing:
        html = html[:existing.start()] + block[0] + html[existing.end():]
    else:
        anchor = method.search(html)
        if anchor is None:
            raise ValueError(f"Could not locate the FEM method description in {page}")
        html = html[:anchor.start()] + block[0] + html[anchor.start():]
    (fresh/page).write_text(html)
(fresh/"assets/fem-elements.svg").write_bytes((local/"assets/fem-elements.svg").read_bytes())
shutil.copytree(local/"assets/fem-surfaces", fresh/"assets/fem-surfaces", dirs_exist_ok=True)

pattern = r'      <!-- LABMFA CREDITS START -->.*?<!-- LABMFA CREDITS END -->\n'
credits = re.search(pattern, (local/"index.html").read_text(), re.S)
if credits:
    html = (fresh/"index.html").read_text()
    html = re.sub(pattern, '', html, flags=re.S)
    anchor = r'(<p\b[^>]*data-i18n="menu.hero.stack"[^>]*>.*?</p>\n)'
    html, count = re.subn(anchor, lambda m: m[0] + credits[0], html, count=1, flags=re.S)
    if count != 1:
        raise ValueError("Could not place the LabMFA profile credits in the downloaded menu")
    (fresh/"index.html").write_text(html)
for lang in ("en", "pt"):
    path = Path(f"assets/i18n/common.{lang}.json")
    labels = json.loads((fresh/path).read_text())
    custom = json.loads((local/path).read_text())
    prefixes = ("airfoil.", "fem.", "quad5.") + (("menu.credits.",) if credits else ())
    labels.update({key: value for key, value in custom.items() if key.startswith(prefixes)})
    (fresh/path).write_text(json.dumps(labels, ensure_ascii=False, indent=2) + "\n")
PY

# Replace the old copy only now that everything above has succeeded.
rm -rf "$DEST"
mv "$TMP/app" "$DEST"

echo "OK: $DEST synced to $TAG ($(find "$DEST" -type f | wc -l | tr -d ' ') files)"
