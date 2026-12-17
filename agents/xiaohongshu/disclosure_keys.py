"""Same reviewed primary disclosure maps cosmetic claim variants to one event."""
import hashlib,json,re,unicodedata
from urllib.parse import urlsplit,urlunsplit
from funding_rounds import round_signature
from public_evidence_review import money_signature

def disclosure_anchor(subject,url,quote):
 compact=lambda value:re.sub(r'\s+','',unicodedata.normalize('NFKC',value or '')).casefold()
 parsed=urlsplit(url);url=urlunsplit((parsed.scheme.lower(),parsed.netloc.lower(),parsed.path.rstrip('/'),'',''))
 round_=round_signature(quote)
 fragment=re.search(r'\$\s*\d[\d,.]*\s*(?:million|billion|[mb]\b)?|(?:近|约|超|数)?\d[\d,.]*\s*(?:亿|万)\s*(?:美元|人民币|元)|(?:近|约|超|数)[千百十]?[亿万](?:美元|人民币|元)?',quote,re.I)
 money=money_signature(fragment.group()) if fragment else None
 amount=[str(money[0]),money[1]] if money else compact(fragment.group()) if fragment else None
 identity=[compact(subject),url,round_,amount]
 if not round_:identity.append(compact(quote))
 return hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()
