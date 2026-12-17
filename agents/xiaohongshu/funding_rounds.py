"""Conservative funding round identity, shared by admission and field checks."""
import re
def round_signature(value):
 import unicodedata
 text=unicodedata.normalize('NFKC',value or '').casefold();found=[]
 def record(match,label):
  suffix=match.group(2) or ''
  found.append(label+('_'+suffix if suffix.isdigit() else '_plus'*len(suffix)))
 for match in re.finditer(r'(?<![a-z])pre[-\s]*([a-z])([0-9]+|\+{1,3})?(?![a-z0-9+])',text):record(match,'pre'+match.group(1))
 text=re.sub(r'(?<![a-z])pre[-\s]*[a-z](?:[0-9]+|\+{1,3})?(?![a-z0-9+])', ' ',text)
 for match in re.finditer(r'(?<![a-z])series\s*([a-z])([0-9]+|\+{1,3})?(?![a-z0-9+])',text):record(match,'series'+match.group(1))
 text=re.sub(r'(?<![a-z])series\s*[a-z](?:[0-9]+|\+{1,3})?(?![a-z0-9+])', ' ',text)
 for match in re.finditer(r'(种子|天使|\bseed\b|\bangel\b)\s*(\+{1,3}|plus)?',text):
  label='seed' if match.group(1) in ['种子','seed'] else 'angel'
  found.append(label+('_plus' if match.group(2) else ''))
 for match in re.finditer(r'(?<![a-z])([a-z])([0-9]+|\+{1,3})?\s*轮',text):record(match,'series'+match.group(1))
 if not found:return None
 signature='|'.join(sorted(set(found)))
 if re.search(r'[a-z]轮系列|种子轮系列|天使轮系列',text):signature='aggregate:'+signature
 return signature
