"""Extract note IDs from supported official paths; a profile ID is never a note ID."""
import re
from urllib.parse import urlsplit

def note_id_from_url(url):
 parts=urlsplit(url)
 if parts.hostname not in ['www.xiaohongshu.com','www.rednote.com']:return None
 path=parts.path
 match=re.fullmatch(r'/(?:explore|search_result)/([a-f0-9]{24})/?',path)
 if match:return match[1]
 match=re.fullmatch(r'/user/profile/[a-f0-9]{24}/([a-f0-9]{24})/?',path)
 return match[1] if match else None
