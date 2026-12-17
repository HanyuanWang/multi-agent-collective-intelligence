"""Bounded lexical query hints. No network, database writes or truth assertions."""
from __future__ import annotations
import re
import unicodedata

NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
TOKEN = rf'{NUMBER}|[a-z][a-z0-9_-]*|[\u4e00-\u9fff]+'
AMOUNT = rf'(?<![A-Za-z0-9.])({NUMBER})\s*(%|％|万亿|百亿|十亿|亿元|亿|百万|千万|万元|万|千|美元|人民币|元|USD|CNY|RMB|billion|million|tokens?|分|倍)?'
CURRENCY_GROUPS = (('美元','USD','US$'),('人民币','CNY','RMB'))
UNIT_GROUPS = (('billion','十亿'),('million','百万'))
def normalize(text):
    return unicodedata.normalize('NFKC',str(text or '')).casefold()

def term_pattern(term):
    term=str(term).strip()
    if not term:return r'(?!)'
    pattern=re.escape(term)
    if term[0].isascii() and term[0].isalnum():pattern=r'(?<![A-Za-z0-9])'+pattern
    if term[-1].isascii() and term[-1].isalnum():pattern+=r'(?![A-Za-z0-9])'
    return pattern

def contains(text,term):
    return bool(re.search(term_pattern(term),str(text or ''),re.I))

def tokens(text):
    out=[]
    for token in re.findall(TOKEN,normalize(text)):
        if re.fullmatch(NUMBER,token):out.append(token.replace(',',''))
        elif re.match('[a-z]',token) or len(token)==1:out.append(token)
        else:out.extend(token[i:i+2] for i in range(len(token)-1))
    return out

def number_constraints(query):
    result=[]
    for match in re.finditer(AMOUNT,normalize(query),re.I):
        raw,unit=match.groups()
        # A bare year is a date clue, not an amount or a body-match constraint.
        if not unit and '.' not in raw and ',' not in raw:continue
        value=raw.replace(',','')
        whole,sep,fraction=value.partition('.')
        whole=str(int(whole))
        integer_pattern=re.escape(whole)
        if len(whole)>3:
            grouped=f"{int(whole):,}"
            integer_pattern='(?:'+integer_pattern+'|'+re.escape(grouped)+')'
        if sep:
            fraction=fraction.rstrip('0')
            suffix=r'\.'+re.escape(fraction)+'0*' if fraction else r'(?:\.0+)?'
        else:suffix=r'(?:\.0+)?'
        pattern=r'(?<![0-9.,])'+integer_pattern+suffix+r'(?![0-9.])'
        value_pattern=pattern
        unit_names=None
        if unit:
            unit_names=next((list(group) for group in CURRENCY_GROUPS+UNIT_GROUPS if unit.casefold() in [x.casefold() for x in group]),None)
            if unit_names is None:unit_names=[unit]
            # Units attach to the value: 0.5 million is not 0.5 billion.
            # No automatic cross-scale or exchange-rate conversion is claimed.
            pattern+=r'\s*(?:'+'|'.join(re.escape(x) for x in unit_names)+')'
        result.append({'literal':match.group(0),'value':value,'unit':unit or None,'pattern':pattern,'value_pattern':value_pattern})
    return list({x['pattern']:x for x in result}.values())

def entity_hints(query,catalog):
    matches=[]
    for row in catalog:
        if row.get('review_status')!='AGENT_VERIFIED' or row.get('entity_type')!='Company':continue
        values=[row.get('canonical_name'),row.get('chinese_name'),row.get('english_name')]
        aliases=row.get('aliases') or []
        values.extend(aliases if isinstance(aliases,list) else [])
        trusted=row.get('trusted_fields') or {}
        if isinstance(trusted,dict):
            for key in ('canonical_name','chinese_name','english_name'):
                values.append(trusted.get(key))
            aliases=trusted.get('verified_aliases') or []
            values.extend(aliases if isinstance(aliases,list) else [])
        names=list(dict.fromkeys(n.strip() for n in values if isinstance(n,str) and 2<=len(n.strip())<=120))
        matched=[n for n in names if contains(query,n)]
        if matched:
            matches.append({'entity_id':row.get('id'),'canonical_name':row['canonical_name'],
                'matched_names':matched,'names':names,'basis':'STORED_VERIFIED_ENTITY_NAMES_RETRIEVAL_HINT_ONLY'})
    # Reject ambiguous alias normalization; literal query search remains available.
    owners={}
    for match in matches:
        for name in match['matched_names']:owners.setdefault(normalize(name),set()).add(match['entity_id'])
    return [m for m in matches if all(len(owners[normalize(n)])==1 for n in m['matched_names'])]

def query_hints(query,catalog=()):
    entities=entity_hints(query,catalog);numbers=number_constraints(query)
    literal=[m.group(0) for m in re.finditer(r'[A-Za-z][A-Za-z0-9_-]{1,}|[\u4e00-\u9fff]{2,12}',str(query))]
    names=[n for e in entities for n in e['names']]
    units=[];unit_groups=[]
    for group in CURRENCY_GROUPS+UNIT_GROUPS:
        if any(contains(query,v) for v in group):units.extend(group);unit_groups.append(list(group))
    return {'entities':entities,'entity_terms':list(dict.fromkeys(names)),
            'numeric_constraints':numbers,'literal_terms':list(dict.fromkeys(literal)),
            'unit_terms':list(dict.fromkeys(units)),'unit_groups':unit_groups,
            'query_terms':list(dict.fromkeys(names+[n['value'] for n in numbers]+literal+units))}
