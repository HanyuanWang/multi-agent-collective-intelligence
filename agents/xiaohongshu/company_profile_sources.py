"""Read-only source assembly. Never downloads images or runs OCR."""
import hashlib
import json
from company_profile_contract import PROMPT_VERSION, TAXONOMY_VERSION
from company_profile_source_priority import load_reviews
from company_profile_candidate_index import note_candidates


def build_case(c, company, max_characters=24000, max_unit_characters=6000):
    ids = [r['id'] for r in c.execute('''with recursive family as (
        select id from companies where id=%s union
        select c.id from companies c join family f on c.merged_into=f.id)
        select id from family''', (company['id'],)).fetchall()]
    aliases = [company['name']] + [r['alias'] for r in c.execute(
        'select distinct alias from company_aliases where company_id=ANY(%s) and verified=true order by alias', (ids,)).fetchall()]
    notes = c.execute('''select n.* from raw_notes n where note_id in (
        select note_id from note_company_mentions where company_id=ANY(%s)
        union select l.note_id from venture_project_links l join venture_projects p using(project_id) where p.company_id=ANY(%s)
        union select note_id from entity_person_companies where company_id=ANY(%s)
        union select note_id from entity_named_mentions where company_id=ANY(%s))
        order by published_at desc nulls last,note_id''', (ids, ids, ids, ids)).fetchall()
    association_method = 'EXISTING_ENTITY_RELATION'
    identity_review_reason = None
    if not notes:
        from entity_gate import name_gate
        identity_review_reason = name_gate(company['name'])
        # Fallback candidates are not an entity merge or a verified identity.
        # Avoid short/generic aliases; the model must still bind each claim.
        searchable = [a for a in aliases if isinstance(a,str) and len(a.strip())>=3]
        if searchable:
            notes = c.execute('''select n.* from raw_notes n where
                exists(select 1 from unnest(%s::text[]) alias where strpos(lower(coalesce(n.body,'')),lower(alias))>0)
                or n.note_id in (select a.note_id from image_assets a join image_evidence e using(image_id)
                  where exists(select 1 from unnest(%s::text[]) alias where strpos(lower(e.evidence_text),lower(alias))>0))
                order by n.published_at desc nulls last,n.note_id''',(searchable,searchable)).fetchall()
            if notes:
                association_method = 'NAME_MATCH_CANDIDATE_REQUIRES_SUBJECT_CHECK'
    # Candidate mentions supplement existing relations; they never verify identity.
    existing_ids={n['note_id'] for n in notes}
    candidate_records=note_candidates(c,company['id'])
    candidate_meta={r['note_id']:r for r in candidate_records}
    candidates={nid:meta for nid,meta in candidate_meta.items() if nid not in existing_ids}
    if candidates:
        notes.extend(c.execute('''select * from raw_notes where note_id=ANY(%s)
            order by published_at desc nulls last,note_id''',(list(candidates),)).fetchall())
    source_reviews=load_reviews(c,company['id'])
    # Stable order preserves prior hashes when no verified source reviews exist.
    notes.sort(key=lambda n:source_reviews.get(n['source_account_id'],{}).get('priority',5))
    units, manifest = [], []
    for n in notes:
        payload = n['payload'] or {}
        base = {'note_id': n['note_id'], 'url': n['original_url'],
                'author': n['source_account_id'] or payload.get('author_id'),
                'published_at': n['published_at'].isoformat() if n['published_at'] else None,
                'collected_at': n['collected_at'].isoformat() if n['collected_at'] else None,
                'title': payload.get('title'), 'trusted_attribution': None}
        if candidate:=candidate_meta.get(n['note_id']):
            base['association_method']='NAME_MATCH_CANDIDATE_REQUIRES_SUBJECT_CHECK'
            base['matched_aliases']=candidate['matched_aliases']
            base['match_kinds']=candidate['match_kinds']
        if review:=source_reviews.get(n['source_account_id']):
            base['trusted_attribution']=review['attribution']
            base['source_identity_review']=review
        images = c.execute('''select a.image_id,a.image_index,a.image_hash,a.extraction_status,
            e.evidence_id,e.evidence_text,e.evidence_bbox,e.extraction_confidence,e.evidence_type,e.extraction_method
            from image_assets a left join image_evidence e using(image_id)
            where a.note_id=%s order by a.image_index,e.reading_order,e.evidence_id''', (n['note_id'],)).fetchall()
        manifest.append({**base, 'body_status': n['body_status'], 'content_hash': n['content_hash'],
            'image_count': len({str(im['image_id']) for im in images}),
            'images': [{k: str(v) if k in ('image_id', 'evidence_id') and v is not None else v
                        for k, v in im.items()} for im in images]})
        if n['body']:
            units.append({**base, 'type': 'NOTE_TEXT', 'text': n['body'], 'offset': 0})
        for im in images:
            if not im['evidence_text'] or (im['extraction_confidence'] or 0) < 0.7:
                continue
            units.append({**base, 'type': 'IMAGE_OCR', 'text': im['evidence_text'], 'offset': 0,
                'image_id': str(im['image_id']), 'evidence_id': str(im['evidence_id']),
                'bbox': im['evidence_bbox'], 'image_index': im['image_index'],
                'original_evidence_type': im['evidence_type'], 'extraction_method': im['extraction_method']})
    # Interleave modalities so an abundance of body text cannot suppress all image evidence.
    text_units = [u for u in units if u['type'] == 'NOTE_TEXT']
    image_units = [u for u in units if u['type'] != 'NOTE_TEXT']
    ordered = []
    for i in range(max(len(text_units), len(image_units), 0)):
        if i < len(image_units):
            ordered.append(image_units[i])
        if i < len(text_units):
            ordered.append(text_units[i])
    selected, remaining = [], max_characters
    for u in ordered:
        if remaining <= 0:
            break
        limit = min(max_unit_characters or remaining, remaining)
        text = u['text']
        pos = min((text.casefold().find(a.casefold()) for a in aliases
                   if a and a.casefold() in text.casefold()), default=0)
        start = max(0, pos - 800) if len(text) > limit else 0
        excerpt = text[start:start + limit]
        selected.append({**u, 'text': excerpt, 'offset': start, 'truncated': len(excerpt) < len(text)})
        remaining -= len(excerpt)
    digest = hashlib.sha256(json.dumps([PROMPT_VERSION, TAXONOMY_VERSION, aliases, manifest, units],
                           ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    return {'company_id': str(company['id']), 'name': company['name'], 'verified_aliases': aliases[1:],
            'association_method':association_method,
            'additional_candidate_note_count':len(candidates),
            'identity_review_reason':identity_review_reason,
            'units': selected, 'source_manifest': manifest, 'source_note_ids': [n['note_id'] for n in notes],
            'input_hash': digest, 'total_units': len(units), 'omitted_units': len(units) - len(selected),
            'truncated_units': sum(u['truncated'] for u in selected),
            'source_count': len(notes), 'ocr_units_available': len(image_units)}
