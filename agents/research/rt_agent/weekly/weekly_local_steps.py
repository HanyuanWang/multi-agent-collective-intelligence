"""Existing-data handlers. Network enrichment and startup checks remain separate."""
from datetime import datetime,timezone
from psycopg.types.json import Jsonb
from .weekly_context import read_context
from .weekly_scoring import reuse_scores

def local_handlers(connection):
    def check(pause):
        if pause():raise RuntimeError('Paused before author data operation')

    def identity(job,item,pause):
        check(pause)
        with connection() as c:
            profile=c.execute('SELECT author_id,name,identity_status,personal_website FROM author_profiles WHERE author_id=%s',(item['author_id'],)).fetchone()
            claims=c.execute("SELECT provider,external_id,evidence_id FROM author_identity_claims WHERE author_id=%s AND status='confirmed'",(item['author_id'],)).fetchall()
        if not profile or profile['identity_status']!='confirmed' or not claims:raise ValueError('Identity requires review')
        background=item['selection_evidence'].get('background_evidence')
        if not background or not background.get('url'):raise ValueError('Academic background evidence missing')
        return {'profile':{**profile,'author_id':str(profile['author_id'])},
          'claims':[{**r,'evidence_id':str(r['evidence_id'])} for r in claims],
          'background_evidence':background,'verification_mode':'reused_confirmed_identity'}

    def results(job,item,pause):
        check(pause)
        with connection() as c:
            context,fingerprint=read_context(c,item['author_id'])
            total=c.execute("SELECT count(*) n FROM author_external_works WHERE author_id=%s AND binding_status='confirmed'",(item['author_id'],)).fetchone()['n']
        return {'paper_bindings':context['paper_counts'],'external_confirmed_records':total,
          'sample_paper_ids':[p['paper_id'] for p in context['recent_confirmed_paper_sample']],
          'source_fingerprint':fingerprint,'count_note':'Distinct database records; not a deduplicated total across sources',
          'verification_mode':'existing_sources_reused'}

    def scoring(job,item,pause):
        check(pause)
        with connection() as c:dimensions=reuse_scores(c,item['author_id'])
        return {'dimensions':dimensions,'method':'existing_versioned_scores_reused; missing evidence remains null'}

    def profile_saved(job,item,pause):
        check(pause)
        scores=item['checkpoint'].get('scoring',{}).get('dimensions')
        if not scores:raise ValueError('Scoring checkpoint missing')
        at=datetime.now(timezone.utc).isoformat()
        with connection() as c:
            # Preserve historical author reports and score formulas. The weekly
            # record references them and schedules the established page refresh.
            c.execute("""UPDATE weekly_scholar_items SET score_status=%s,updated_at=now()
              WHERE job_id=%s AND author_id=%s""",(Jsonb(scores),job['job_id'],item['author_id']))
            c.execute("""INSERT INTO author_refresh_queue(author_id) VALUES(%s)
              ON CONFLICT(author_id) DO UPDATE SET revision=author_refresh_queue.revision+1,
              status=CASE WHEN author_refresh_queue.status='running' THEN 'running' ELSE 'pending' END,
              due_at=now(),updated_at=now()""",(item['author_id'],))
        return {'author_id':str(item['author_id']),'saved_at':at,'storage':'weekly_scholar_items.score_status',
          'profile_mode':'existing_profile_retained','web_refresh':'queued'}

    return {'identity':identity,'results':results,'scoring':scoring,'profile_saved':profile_saved}
