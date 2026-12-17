"""Evidence checks for code availability; never imports or runs project code."""
import ast
import hashlib
import re
from urllib.parse import quote

VERSION='paper-code-implementation-evidence-20261104.1'
CODE=re.compile(r'\.(?:py|rs|cpp|cc|c|cu|js|ts|go|jl|ipynb|sh)$',re.I)


def implementation_signals(document):
    """Only actual pinned source contents count; a tree or README is insufficient."""
    metadata=document.get('metadata',document)
    commit=metadata.get('commit_sha') or document.get('commit_sha') or document.get('version')
    repository=(document.get('source_url') or metadata.get('source_url') or '').rstrip('/')
    if not isinstance(commit,str) or not re.fullmatch('[a-fA-F0-9]{40}',commit):return []
    result=[]
    for section in document.get('sections',[]):
        locator=section.get('locator') or {};path=locator.get('path') or section.get('heading','')
        text=section.get('text','')
        if not isinstance(path,str) or not CODE.search(path) or not isinstance(text,str) or len(text)>180000:continue
        if re.search(r'(?:^|/)(?:tests?|examples?|docs?|prompts?|__pycache__)(?:/|$)|(?:^|/)(?:setup|conftest|__init__)\.py$',path,re.I):continue
        if locator.get('commit_sha')!=commit:continue
        url=repository+'/blob/'+commit+'/'+quote(path,safe='/')
        if (locator.get('source_url') or url)!=url:continue
        if path.lower().endswith('.py'):
            try:
                parsed=ast.parse(text)
            except (SyntaxError,ValueError,MemoryError):continue
            definitions=[node for node in ast.walk(parsed) if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))]
            if not definitions:continue
            node=min(definitions,key=lambda n:n.lineno);line=node.lineno
            excerpt=text.splitlines()[line-1]
        else:
            # The initial strict verifier supports parsed Python. Other source
            # files remain acquired, with implementation identity pending review.
            continue
        result.append({'signal':'implementation_file','source_url':url,'quote':excerpt,
            'raw_sha256':hashlib.sha256(text.encode()).hexdigest(),
            'locator':{'path':path,'commit_sha':commit,'line_start':line,'line_end':line,
                       'content_sha256':hashlib.sha256(text.encode()).hexdigest()},
            'validation':'Python definitions parsed without execution','code_executed':False,
            'scope':'Observed source file, not complete repository coverage or independent reproduction'})
    return result


def availability(document):
    sections=document.get('sections',[])
    readme='\n'.join(s.get('text','') for s in sections if re.search(r'(?:^|/)readme',s.get('heading',''),re.I))
    prompt=re.search(r'prompt templates? only|prompts? only|does not include runtime code',readme,re.I)
    files=document.get('files')
    complete=document.get('coverage',{}).get('tree_truncated') is False and isinstance(files,dict)
    code_paths=[p for p in files or {} if CODE.search(p)]
    if prompt:
        line=readme[:prompt.start()].count('\n')+1
        return 'prompt_only_repository',{'signal':'prompt_only_scope','source_url':document.get('source_url'),
          'quote':readme[max(0,prompt.start()-80):prompt.end()+140],
          'locator':{'path':'README.md','line_start':line,'commit_sha':document.get('metadata',{}).get('commit_sha')}}
    if complete and not code_paths:
        return 'implementation_not_present_at_observed_commit',{
          'signal':'complete_observed_tree_has_no_implementation_files','source_url':document.get('source_url'),
          'quote':'; '.join(sorted(files)),
          'locator':{'type':'github_tree','commit_sha':document.get('metadata',{}).get('commit_sha')},
          'scope':'Only the observed commit/default branch; other branches or external code remain unknown'}
    return None,None


def reference_kind(link):
    locator=link.get('locator') or {};section=str(locator.get('section',''))
    if re.search(r'^(?:arxiv/html_feedback|brucemiller/latexml)(?:/|$)',str(link.get('url','')).removeprefix('https://github.com/').removeprefix('http://github.com/'),re.I):
        return 'publisher_infrastructure_link'
    if str(locator.get('element_id','')).startswith('bib.') or re.search(r'references|bibliography',section,re.I):
        return 'bibliographic_reference'
    context=link.get('context') or link.get('quote') or ''
    if re.search(r'^\s*\[\d+\]\s*'+re.escape(link.get('original_url') or link.get('url',''))+r'\s*$',context,re.M):
        return 'bibliographic_reference'
    if 'examples and implementations of the introduced standard algorithms' in context:
        return 'reference_implementation'
    return None
