"""Independent human-review ledger; models/rules cannot manufacture ground truth."""
import hashlib
import math
import random
from collections import defaultdict
from psycopg.types.json import Jsonb
import wi_db as db


def wilson(correct,total,z=1.959963984540054):
    if total<=0:return {'estimate':None,'low':None,'high':None,'n':0}
    p=correct/total;d=1+z*z/total
    center=(p+z*z/(2*total))/d
    margin=z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/d
    return {'estimate':p,'low':max(0,center-margin),'high':min(1,center+margin),'n':total}


def freeze_sample(size=200):
    import wi_scope
    scope=wi_scope.current_scope()
    if not scope:raise ValueError('尚未冻结来源范围')
    size=max(1,min(int(size),2000))
    tuning=db.one("SELECT value FROM runtime_state WHERE key='quality-tuning-articles'")
    excluded=set((tuning or {}).get('value',{}).get('article_ids',[]))
    rows=db.rows('SELECT * FROM directory_articles WHERE scope_version=%s',(scope['version_id'],))
    eligible=[r for r in rows if r.get('article_id') not in excluded and r['temporal_class'] in ('HISTORICAL','INCREMENTAL')]
    seed=db.uid();rng=random.Random(int(hashlib.sha256(seed.encode()).hexdigest(),16))
    strata=defaultdict(list)
    for row in eligible:
        stamp=row.get('published_at')
        month=stamp.strftime('%Y-%m') if stamp else 'UNKNOWN'
        strata[(row['account_id'],month,row['relevance'])].append(row['id'])
    for values in strata.values():rng.shuffle(values)
    selected=[]
    keys=list(strata);rng.shuffle(keys)
    while len(selected)<min(size,len(eligible)):
        for key in keys:
            if strata[key]:selected.append(strata[key].pop())
            if len(selected)>=min(size,len(eligible)):break
    return db.one('''INSERT INTO quality_batches(id,scope_version,seed,method,eligible_count,sample_ids)
        VALUES(%s,%s,%s,%s,%s,%s) RETURNING *''',
        (db.uid(),scope['version_id'],seed,'分账号、自然月、筛选状态冻结随机抽样；包含排除项；排除已用于调试的文章；须验收方独立人工标注',len(eligible),Jsonb(selected)))


def record_review(data):
    batch=db.one('SELECT * FROM quality_batches WHERE id=%s',(data['batch_id'],))
    if not batch or data['directory_id'] not in batch['sample_ids']:raise ValueError('此目录项不在冻结独立抽样中')
    if not data.get('independent'):raise ValueError('此验收口径要求独立人工标注，模型或规则自评不能替代')
    n=int(data['checked_facts']);correct=int(data['supported_correct']);gold=int(data['annotated_target_facts']);found=int(data['correctly_extracted'])
    if min(n,correct,gold,found)<0 or correct>n or found>gold:raise ValueError('人工核验分子分母不平衡')
    if data['gold_relevance'] not in ('RELATED','UNRELATED','PENDING'):raise ValueError('无效人工相关性标注')
    return db.one('''INSERT INTO quality_reviews(id,batch_id,directory_id,reviewer,independent,checked_facts,
      supported_correct,annotated_target_facts,correctly_extracted,gold_relevance,severe_errors,notes)
      VALUES(%s,%s,%s,%s,true,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
      (db.uid(),data['batch_id'],data['directory_id'],data['reviewer'],n,correct,gold,found,
       data['gold_relevance'],Jsonb(data.get('severe_errors',[])),data.get('notes','')))


def metrics():
    rows=db.rows('''SELECT r.*,d.account_id,d.relevance,d.published_at FROM quality_reviews r
        JOIN directory_articles d ON d.id=r.directory_id WHERE r.independent''')
    precision=wilson(sum(r['supported_correct'] for r in rows),sum(r['checked_facts'] for r in rows))
    recall=wilson(sum(r['correctly_extracted'] for r in rows),sum(r['annotated_target_facts'] for r in rows))
    gold_related=[r for r in rows if r['gold_relevance']=='RELATED']
    screening=wilson(sum(r['relevance']=='RELATED' for r in gold_related),len(gold_related))
    severe=[{'directory_id':r['directory_id'],'errors':r['severe_errors']} for r in rows if r['severe_errors']]
    # Even point estimates above98/95 do not establish population quality.
    passed=(not severe and precision['low'] is not None and precision['low']>=.98
            and recall['low'] is not None and recall['low']>=.95 and screening['low'] is not None and screening['low']>=.95)
    return {'status':'BLOCKED_SEVERE_ERROR' if severe else 'PASSED_REVIEWED_SAMPLE' if passed else 'PENDING_INDEPENDENT_REVIEW',
            'precision':precision,'fact_recall':recall,'screening_recall':screening,'confidence':.95,
            'sample_articles':len({r['directory_id'] for r in rows}),
            'excluded_articles_reviewed':sum(r['relevance']=='UNRELATED' for r in rows),
            'severe_errors':severe,'population_validation':'待验证；抽样通过也不豁免已知缺口'}
