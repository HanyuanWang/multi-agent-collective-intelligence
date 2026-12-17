"""Lossless, deterministic source partitions with original offsets preserved."""
import hashlib
import json

VERSION='complete-source-chunks-1'

def partition(case,max_characters=16000,max_units=600,overlap=256):
    if max_characters<=overlap or max_units<1 or overlap<0:
        raise ValueError('INVALID_CHUNK_LIMITS')
    chunks=[];current=[];characters=0
    def emit():
        nonlocal current,characters
        if not current:return
        digest=hashlib.sha256(json.dumps([VERSION,case['input_hash'],current],sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
        chunks.append({**case,'units':current,'chunk_index':len(chunks),'chunk_hash':digest,
                       'omitted_units':0,'truncated_units':0,'partial_source_partition':True})
        current=[];characters=0
    note_order={n:i for i,n in enumerate(case.get('source_note_ids',[]))}
    indexed=list(enumerate(case['units']))
    indexed.sort(key=lambda pair:(note_order.get(pair[1].get('note_id'),0),
                                  pair[1].get('type')!='NOTE_TEXT',pair[0]))
    for index,unit in indexed:
        text=unit['text'];start=0
        while start<len(text):
            end=min(start+max_characters,len(text))
            piece={**unit,'text':text[start:end],'offset':unit.get('offset',0)+start,
                   'full_unit_index':index,'truncated':False}
            if unit.get('note_id') in note_order:
                piece['source_group']=note_order[unit['note_id']]
                if unit.get('image_index') is not None:piece['image_group']=unit['image_index']
            if current and (characters+len(piece['text'])>max_characters or len(current)>=max_units):emit()
            current.append(piece);characters+=len(piece['text'])
            if end==len(text):break
            start=end-overlap
    emit()
    return chunks

def assert_complete(case,chunks):
    intervals={i:[] for i in range(len(case['units']))}
    for chunk in chunks:
        for piece in chunk['units']:
            i=piece['full_unit_index'];original=case['units'][i]
            start=piece['offset']-original.get('offset',0)
            assert original['text'][start:start+len(piece['text'])]==piece['text']
            intervals[i].append((start,start+len(piece['text'])))
    for i,ranges in intervals.items():
        end=0
        for left,right in sorted(ranges):
            assert left<=end,'SOURCE_GAP'
            end=max(end,right)
        assert end==len(case['units'][i]['text']),'SOURCE_INCOMPLETE'
    return True
