"""Local administration; secrets are written only to a new owner-only D: file."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import argparse,json,os,subprocess
import wi_db as db
from wi_reference_access import issue_key

def protected_file(path):
    path=Path(path).resolve()
    if path.drive.casefold()!='d:':raise ValueError('API key files must remain on D:')
    if path.exists():raise FileExistsError('Token file already exists; preserved')
    path.parent.mkdir(parents=True,exist_ok=True)
    handle=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(handle)
    if os.name=='nt':
        result=subprocess.run(['powershell','-NoProfile','-Command',
          '[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value'],
          check=True,capture_output=True,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
        sid=result.stdout.strip()
        if not sid.startswith('S-1-'):raise RuntimeError('Unable to confirm current-user file ownership')
        subprocess.run(['icacls',str(path),'/inheritance:r','/grant:r','*'+sid+':(F)'],
                       check=True,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
    return path

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    issue=sub.add_parser('issue-key');issue.add_argument('--name',required=True);issue.add_argument('--token-file',required=True)
    issue.add_argument('--scopes',default='search,read,refresh');issue.add_argument('--minute-limit',type=int,default=30)
    issue.add_argument('--daily-limit',type=int,default=1000)
    revoke=sub.add_parser('revoke-key');revoke.add_argument('--client-id',required=True)
    topics=sub.add_parser('import-topics');topics.add_argument('--file',required=True)
    grant=sub.add_parser('grant-fulltext');grant.add_argument('--article-id',required=True)
    grant.add_argument('--rights-basis',required=True);grant.add_argument('--granted-by',required=True)
    args=parser.parse_args()
    if args.command=='issue-key':
        if not 1<=args.minute_limit<=300 or not 1<=args.daily_limit<=100000:raise ValueError('Invalid client limits')
        path=protected_file(args.token_file);client,key=issue_key(args.name,args.scopes.split(','),args.minute_limit,args.daily_limit)
        try:path.write_text(key,encoding='utf-8')
        except Exception:
            db.one('UPDATE reference_clients SET active=false WHERE client_id=%s RETURNING client_id',(client['client_id'],))
            raise
        print(json.dumps({**client,'token_file':str(path),'secret_printed':False},default=str,ensure_ascii=False))
    elif args.command=='revoke-key':
        row=db.one('UPDATE reference_clients SET active=false WHERE client_id=%s RETURNING client_id,name,active',(args.client_id,))
        print(json.dumps(row or {'found':False},ensure_ascii=False))
    elif args.command=='import-topics':
        rows=json.loads(Path(args.file).read_text('utf-8-sig'))
        if not isinstance(rows,list) or not rows or len(rows)>100:raise ValueError('Expected 1..100 topic configuration rows')
        with db.connection() as conn:
            for r in rows:
                if not isinstance(r,dict) or not r.get('topic_id') or not r.get('topic_name'):raise ValueError('Topic ID and name required')
                for k in ('aliases','english_terms','subtopics','related_topics','negative_terms'):
                    if not isinstance(r.get(k,[]),list) or len(r.get(k,[]))>100:raise ValueError('Invalid term collection')
                conn.execute('''INSERT INTO research_topics(topic_id,topic_name,aliases,english_terms,subtopics,related_topics,negative_terms)
                  VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(topic_id) DO UPDATE
                  SET topic_name=EXCLUDED.topic_name,aliases=EXCLUDED.aliases,english_terms=EXCLUDED.english_terms,
                  subtopics=EXCLUDED.subtopics,related_topics=EXCLUDED.related_topics,negative_terms=EXCLUDED.negative_terms,updated_at=now()''',
                  (r['topic_id'],r['topic_name'],*[db.Jsonb(r.get(k,[])) for k in ('aliases','english_terms','subtopics','related_topics','negative_terms')]))
        print(json.dumps({'updated_topic_ids':[r['topic_id'] for r in rows]},ensure_ascii=False))
    elif args.command=='grant-fulltext':
        # Local operator must already have the right to redistribute this exact article.
        row=db.one('''INSERT INTO reference_content_grants(article_id,fulltext_export_allowed,rights_basis,granted_by)
          VALUES(%s,true,%s,%s) ON CONFLICT(article_id) DO UPDATE SET fulltext_export_allowed=true,
          rights_basis=EXCLUDED.rights_basis,granted_by=EXCLUDED.granted_by,created_at=now()
          RETURNING article_id,fulltext_export_allowed''',(args.article_id,args.rights_basis,args.granted_by))
        print(json.dumps(row,ensure_ascii=False))

if __name__=='__main__':main()
