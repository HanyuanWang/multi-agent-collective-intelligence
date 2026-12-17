"""Called only following the user's explicit confirmation of completing verification."""
import json
from api import resume_browser
print(json.dumps(resume_browser(),ensure_ascii=False,default=str),flush=True)
