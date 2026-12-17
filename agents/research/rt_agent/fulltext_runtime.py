"""Content identity and budget guards, independent from semantic analysis."""
from datetime import datetime,timezone
import hashlib,re
from pathlib import Path
from .storage_paths import stored_path
from . import acquisition,store

def content_identity(candidate_id,metadata,metadata_version_id):
    identifier=str(metadata.get('arxiv_id') or '')
    match=re.fullmatch(r'(.+)v(\d+)',identifier)
    if match and acquisition._arxiv_id('https://arxiv.org/abs/'+identifier):
        return 'l2-content:'+candidate_id+':arxiv:v'+match[2]
    return 'l2:'+metadata_version_id

def budget_available(role='fulltext'):
    row=store.one('SELECT *,CURRENT_DATE today FROM budget_windows WHERE role=%s',(role,))
    if not row or row['window_start']!=row['today'] or row['used']<row['daily_limit']:return True,0
    return False,max(1,int((row['next_reset_at']-datetime.now(timezone.utc)).total_seconds()))

def refund_unstarted(ticket,error):
    if not ticket or not (getattr(error,'request_started',None) is False or (getattr(error,'code',None)=='provider_busy' and getattr(error,'request_started',None) is not True)):return False
    changed=store.one('''UPDATE budget_windows SET used=GREATEST(0,used-1)
      WHERE role=%s AND window_start=%s RETURNING used''',(ticket['role'],ticket['window_start']))
    ticket.clear()
    return changed is not None

def cached_content(candidate,metadata):
    identifier=str(metadata.get('arxiv_id') or '')
    match=re.fullmatch(r'(.+)v(\d+)',identifier)
    if not match or not acquisition._arxiv_id('https://arxiv.org/abs/'+identifier):return None
    row=store.one('''SELECT a.id artifact_id,v.id version_id,v.version,v.raw_sha256,
      v.document->>'artifact_key' artifact_key,v.document->>'raw_path' raw_path,
      v.extraction->'coverage'->>'deep_analysis_complete' deep_analysis_complete,
      v.document->>'content_status' content_status,jsonb_array_length(COALESCE(v.document->'sections','[]')) sections
      FROM research_artifacts a JOIN artifact_versions v ON v.id=a.current_version
      WHERE a.artifact_key=%s''',(candidate['candidate_key'],))
    if not row or row['version']!='v'+match[2] or row['artifact_key']!=candidate['candidate_key'] or row['content_status']!='fulltext_acquired' or not row['sections']:return None
    path=stored_path(row['raw_path'] or '')
    if not acquisition.allowed_raw_path(path) or not path.is_file():return None
    if hashlib.sha256(path.read_bytes()).hexdigest()!=row['raw_sha256']:return None
    return row
