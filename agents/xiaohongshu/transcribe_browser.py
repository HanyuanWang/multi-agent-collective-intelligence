import json
from pathlib import Path
root=Path(__file__).resolve().parent
p=json.loads((root/'runtime/browser-note-enriched.json').read_text(encoding='utf-8'))
im=p['images'][1]
im['ocr_text']='被字节开除的实习生\n已完成近3000万美元融资\n公司估值达2亿美\n创始人：田柯宇\n项目：蓝之炭\n时间：2026年'
im['ocr_status']='partial_visual_transcription';im['transcription_method']='assistant_visual_reading';im['transcription_scope']='image 1 headline and project labels only; not full-image OCR';im['ocr_blocks']=[]
p['materials_complete']=False
(root/'runtime/browser-note-visual.json').write_text(json.dumps(p,ensure_ascii=False,indent=2),encoding='utf-8')
