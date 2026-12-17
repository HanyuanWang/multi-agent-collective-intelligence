import json,time,socket,importlib
import research_channel as r
import pg_store as s
import research_classify
import research_topic_index
if __name__=='__main__':
 guard=socket.socket();guard.bind(('127.0.0.1',18784));guard.listen(1)
 while True:
  try:
   importlib.reload(r)
   importlib.reload(research_classify)
   with s.db() as c:r.seed(c);r.financing(c);research_topic_index.index(c)
   classified=research_classify.run()
   print(json.dumps(r.model_once() if classified['status']=='classified_all' else classified,ensure_ascii=False),flush=True)
  except Exception as e:print(json.dumps({'error':type(e).__name__+':'+str(e)[:200]}),flush=True)
  time.sleep(45)
