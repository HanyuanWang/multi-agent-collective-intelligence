from . import service as s
PROPS={'investment_theme':{'type':'string'},'technology_subtopics':{'type':'array','items':{'type':'string'},'maxItems':20},
 'geography':{'type':'string'},'project_stage':{'type':'string'},'min_evidence_level':{'type':'string','enum':['A','B','C']},
 'max_results':{'type':'integer','minimum':1,'maximum':50},'search_mode':{'type':'string','enum':['local','local_then_verify']}}
TOOLS={
 'xhs_discover_projects':('Discover saved venture project candidates, with evidence gaps; not a live platform search',PROPS,['investment_theme'],lambda a:s.discover(**a)),
 'xhs_get_project_profile':('Read project profile; registration and independence remain explicit unknowns',{'project_id':{'type':'string'}},['project_id'],lambda a:s.profile(a['project_id'])),
 'xhs_get_project_evidence':('Read exact note/image locations and cached external field evidence',{'project_id':{'type':'string'}},['project_id'],lambda a:s.get_evidence(a['project_id'])),
 'xhs_verify_project':('Persist an idempotent verification request; prioritize existing corpus jobs and reuse evidence, not a claim of verification success',{'project_id':{'type':'string'}},['project_id'],lambda a:s.request_verify(a['project_id'])),
 'xhs_get_watchlist':('List A/B evidence-based triage candidates for a theme',{'investment_theme':{'type':'string'},'max_results':{'type':'integer','minimum':1,'maximum':50}},['investment_theme'],lambda a:s.watchlist(**a))}
