"""Stay alive through backoff/daily guards; exit only after the fixed corpus has review outcomes."""
import datetime,importlib,json,socket,time
import pg_store as s
import corpus_review as review

if __name__=='__main__':
 guard=socket.socket()
 try:guard.bind(('127.0.0.1',18786));guard.listen(1)
 except OSError:raise SystemExit('Corpus review worker already running')
 while True:
  try:
   importlib.reload(review);out=review.tick()
   print(json.dumps({'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),**out},ensure_ascii=False,default=str),flush=True)
   if out['status']=='all_notes_reviewed_publication_still_held':break
  except Exception as exc:print(json.dumps({'status':'corpus_worker_error','error':type(exc).__name__+':'+str(exc)[:500]},ensure_ascii=False),flush=True)
  time.sleep(15)
