"""Mask credential assignments in outbound source text, preserving local originals."""
import re
PATTERN=re.compile(r'''(?i)\b(?:xsec_token|access_token|api_key)\b["']?\s*[:=]\s*["']?[^\s"'&,;<>]+''')

def redact_units(units):
    result=[];count=0
    for unit in units:
        text,n=PATTERN.subn(lambda m:'█'*len(m.group()),unit['text'])
        result.append({**unit,'text':text})
        count+=n
    return result,count
