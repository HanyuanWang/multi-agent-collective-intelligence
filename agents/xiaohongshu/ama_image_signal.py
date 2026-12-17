"""Conservative AMA topic evidence; bare OCR acronym is not an invitation."""
import re
from collections import defaultdict
FULL=re.compile(r'ask\s*me\s*anything|有问必答|问我任何问题',re.I)
ACRONYM=re.compile(r'(?<![a-z0-9])ama(?![a-z0-9])',re.I)
CONTEXT=re.compile(r'创始|创业|投资人|技术团队|研发团队|问答|答疑|提问|随便问|问我|founder|cofounder|\bCEO\b|\bCTO\b|Q&A',re.I)

def assess(blocks):
    groups=defaultdict(list);isolated=[];supported=[]
    for b in blocks:
        if (b.get('metadata') or {}).get('ama_signal_review',{}).get('status')=='REJECTED':continue
        groups[str(b['image_id'])].append(b)
    for rows in groups.values():
        rows=sorted(rows,key=lambda b:b.get('reading_order',0))
        joined='\n'.join(b['evidence_text'] for b in rows)
        if FULL.search(joined):
            supported.append({'image_id':str(rows[0]['image_id']),'basis':'explicit_ask_me_anything_phrase'})
        for b in rows:
            text=b['evidence_text']
            if not ACRONYM.search(text):continue
            if CONTEXT.search(text):supported.append({'image_id':str(b['image_id']),'evidence_id':str(b.get('evidence_id') or ''),'basis':'acronym_with_context_in_same_ocr_block'})
            else:isolated.append({'image_id':str(b['image_id']),'evidence_id':str(b.get('evidence_id') or ''),'basis':'acronym_without_context'})
    return {'status':'CONTEXTUAL_AMA_MENTION' if supported else 'ISOLATED_ACRONYM_REQUIRES_REVIEW' if isolated else 'NO_AMA_SIGNAL','supported':supported,'isolated':isolated}
