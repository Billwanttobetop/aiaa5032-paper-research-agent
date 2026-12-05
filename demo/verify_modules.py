"""Verify A/B/C source snapshots without redistributing the delivery archives."""
from pathlib import Path
import hashlib
import json
root = Path(__file__).resolve().parents[1]
team = root / 'team' if (root / 'team/module_a').is_dir() else root
manifest = json.loads((team / 'provenance/module_hashes.json').read_text())
out = {}
for module, files in manifest.items():
    differences = [rel for rel, expected in files.items()
                   if not (team / rel).is_file()
                   or hashlib.sha256((team / rel).read_bytes()).hexdigest() != expected]
    out[module] = {'checked_files': len(files), 'different': differences}
(root / 'demo/module_verification.json').write_text(json.dumps(out, indent=2))
print(json.dumps(out, indent=2))
if any(v['different'] or not v['checked_files'] for v in out.values()):
    raise SystemExit(1)
