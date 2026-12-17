import json
from pathlib import Path
root=Path(__file__).resolve().parent
from pipeline import extract
p=json.loads((root/'runtime/browser-note-ocr.json').read_text(encoding='utf-8'))
claims=extract(p)
(root/'runtime/browser-extracted-claims.json').write_text(json.dumps(claims,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(claims,ensure_ascii=False,indent=2))
