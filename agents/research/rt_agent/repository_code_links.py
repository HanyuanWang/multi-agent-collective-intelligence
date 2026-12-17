"""Persistent reassessment when either paper content or repository snapshots arrive."""
import copy
import re
from urllib.parse import quote,urlsplit
from . import github_monitor as gm,store


def canonical_repository_link(url):
    """Lexical repo identity only; original URLs remain source evidence."""
    if not isinstance(url,str) or any(ord(c)<33 for c in url) or chr(92) in url:return None
    try:
        parts=urlsplit(url)
        if (parts.scheme not in ('http','https') or parts.hostname not in ('github.com','www.github.com')
            or parts.username or parts.password or parts.port not in (None,80 if parts.scheme=='http' else 443)):
            return None
    except ValueError:return None
    segments=parts.path.strip('/').split('/')
    if len(segments)<2 or any(s in ('','.','..') for s in segments):return None
    owner,repo=segments[:2];repo=repo.removesuffix('.git')
    if not gm._ACCOUNT.fullmatch(owner) or not gm._NAME.fullmatch(owner+'/'+repo) or repo in ('.','..'):return None
    if owner.casefold() in ('orgs','topics','search','settings','marketplace','collections'):return None
    return 'https://github.com/'+owner+'/'+repo


def paper_metadata(paper_document):
    meta=dict(paper_document.get('metadata') or {})
    meta.setdefault('arxiv_id',paper_document.get('artifact_key','').removeprefix('arxiv:'))
    meta['source_url']=paper_document['source_url'];links=[]
    for original in paper_document.get('links',[]):
        link=copy.deepcopy(original)
        if not link.get('context'):
            url=link.get('url','')
            for section in paper_document.get('sections',[]):
                text=section.get('text','');at=text.find(url)
                if url and at>=0:
                    link['context']=text[max(0,at-250):at+len(url)+250]
                    link['locator']=dict(section.get('locator') or {},char_start=max(0,at-250))
                    break
        links.append(link)
    # Preserve the original broken URL and add a source-located derived link.
    # PDF wraps at an owner hyphen; the hyphen itself is never removed.
    known={link.get('url') for link in links}
    for section in paper_document.get('sections',[]):
        if (section.get('locator') or {}).get('type')!='pdf':continue
        text=section.get('text','')
        for match in re.finditer(r'https?://github\.com/[A-Za-z0-9_.]+-\s*\n\s*[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',text):
            literal=match[0];url=re.sub(r'\s*\n\s*','',literal).rstrip('.,')
            if url in known:continue
            try:gm._repository_name({'url':url})
            except Exception:continue
            links.append({'url':url,'text':literal,'context':text[max(0,match.start()-250):match.end()+250],
              'locator':dict(section['locator'],char_start=match.start(),raw_wrapped_url=literal,
                reconstruction='Remove only the PDF line break inside the explicit GitHub URL')})
            known.add(url)
    for link in links:
        original=link.get('url');canonical=canonical_repository_link(original)
        if canonical and canonical!=original:
            link['original_url']=original;link['url']=canonical
            link['locator']=dict(link.get('locator') or {},original_link_url=original,
              normalized_repository_url=canonical,
              repository_identity_normalization='Exact GitHub host, owner and repository; not implementation or official-status evidence')
    meta['code_links']=links;meta['links']=[]
    return meta


def snapshot_document(snapshot):
    root=snapshot['source_url'].rstrip('/');commit=snapshot.get('commit_sha')
    sections=[]
    for path,item in snapshot.get('documents',{}).items():
        locator=dict(item.get('locator') or {},path=path,commit_sha=commit,
                     source_url=root+'/blob/'+str(commit)+'/'+quote(path,safe='/'))
        sections.append({'heading':path,'text':item.get('text',''),'locator':locator})
    return {'source_url':root,'metadata':{'commit_sha':commit,'repository_id':snapshot.get('repository_id')},
            'sections':sections,'files':snapshot.get('files'),'coverage':snapshot.get('coverage',{})}


def assess_repository_document(document,job_id):
    """Stream all acquired papers, without a latest-1000 exclusion."""
    from .monitor_store import save_code_assessment
    result=[]
    with store.connection() as conn:
        with conn.cursor(name='code_papers_'+store.identifier()) as papers:
            papers.execute("""SELECT a.artifact_key,v.id version_id,v.document FROM research_artifacts a
              JOIN artifact_versions v ON v.id=a.current_version WHERE a.kind='paper' ORDER BY a.id""")
            for paper in papers:
                for relation in gm.associate(document,paper_metadata(paper['document'])):
                    repo=gm._repository_name({'url':relation['target']})
                    for signal in relation['evidence']:
                        signal.setdefault('paper_artifact_version_id',paper['version_id'])
                        if signal.get('signal')=='paper_explicit_repository_link':
                            signal.setdefault('raw_sha256',paper['document'].get('raw_sha256'))
                            signal.setdefault('source_version',paper['document'].get('version'))
                    link_id=save_code_assessment(conn,paper['artifact_key'],'github-name:'+repo.casefold(),relation['classification'],
                      relation['signals'],relation['evidence'],job_id)
                    result.append({'link_id':link_id,'paper_key':paper['artifact_key'],'repository':repo,
                                   'status':relation['classification'],'implementation_files_verified':relation['implementation_files_verified']})
    return result


def assess_paper_from_snapshots(document,job_id):
    from .monitor_store import save_code_assessment
    meta=paper_metadata(document);results=[]
    names=set()
    for link in meta['code_links']:
        try:names.add(gm._repository_name({'url':link.get('url','')}))
        except Exception:continue
    with store.connection() as conn:
        for name in sorted(names):
            snap=conn.execute("""SELECT data FROM monitor_snapshots WHERE subject_key LIKE 'github:%%'
              AND lower(rtrim(source_url,'/'))=%s ORDER BY last_seen_at DESC LIMIT 1""",
              ('https://github.com/'+name.casefold(),)).fetchone()
            if not snap:continue
            for relation in gm.associate(snapshot_document(snap['data']),meta):
                for signal in relation['evidence']:signal.setdefault('paper_source_version',document.get('version'))
                lid=save_code_assessment(conn,document['artifact_key'],'github-name:'+name.casefold(),relation['classification'],relation['signals'],relation['evidence'],job_id)
                results.append({'link_id':lid,'paper_key':document['artifact_key'],'status':relation['classification']})
    return results
