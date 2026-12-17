from pathlib import Path as _TaxPath
import importlib.util as _tax_util
_tax_file=_TaxPath(__file__).resolve().parents[2]/'shared_company_taxonomy.py'
_tax_spec=_tax_util.spec_from_file_location('yanxu_shared_company_taxonomy',_tax_file)
_taxonomy=_tax_util.module_from_spec(_tax_spec);_tax_spec.loader.exec_module(_taxonomy)
VERSION=_taxonomy.VERSION
LABELS=_taxonomy.LABELS
PROFILE_VERSION=_taxonomy.PROFILE_VERSION
PROFILE_LABELS=_taxonomy.PROFILE_SECTORS
PROFILE_PARENTS=_taxonomy.PROFILE_PARENTS
profile_sector=_taxonomy.profile_sector
profile_label=_taxonomy.profile_label
profile_parent=_taxonomy.profile_parent
profile_parent_label=_taxonomy.profile_parent_label
profile_children=_taxonomy.profile_children
legacy_keys_for=_taxonomy.legacy_keys_for
legacy_keys_for_parent=_taxonomy.legacy_keys_for_parent

def validate_review(review,evidence):
 canonical=review['primary_sector'] in PROFILE_LABELS
 if not canonical and review['primary_sector'] not in LABELS:raise ValueError('Unknown sector')
 if canonical and review.get('taxonomy_version') not in (None,PROFILE_VERSION):raise ValueError('Sector version mismatch')
 if not review.get('rationale'):raise ValueError('Product-based rationale required')
 if review['evidence_quote'] not in evidence['snapshot_text']:raise ValueError('Quote missing from saved source')
 if review['source_url']!=evidence['source_url']:raise ValueError('Source mismatch')
 if not review.get('evidence_quote'):raise ValueError('Empty evidence quote')
 return {**review,'taxonomy_version':PROFILE_VERSION if canonical else VERSION,'classification_status':'confirmed'}

PROFILE_DDL='''CREATE TABLE IF NOT EXISTS company_sector_profile_versions(
 id bigserial PRIMARY KEY,company_id text NOT NULL REFERENCES research_company_registry_links(company_id),
 input_hash text NOT NULL,primary_sector text NOT NULL CHECK(primary_sector IN ('A1','A2','B1','B2','C1','C2','C3','C4','C5')),
 classification_status text NOT NULL DEFAULT 'confirmed' CHECK(classification_status='confirmed'),
 technology_tags text[] NOT NULL DEFAULT '{}',rationale text NOT NULL,
 evidence_id uuid NOT NULL REFERENCES author_evidence(evidence_id),source_url text NOT NULL,
 evidence_quote text NOT NULL CHECK(length(trim(evidence_quote))>0),
 taxonomy_version text NOT NULL CHECK(taxonomy_version='YX-AI-1.0'),
 classified_at timestamptz NOT NULL DEFAULT now(),UNIQUE(company_id,input_hash));'''

def persist_profile_review(c,company_id,review,evidence):
 import hashlib,json
 checked=validate_review(review,evidence)
 if checked['taxonomy_version']!=PROFILE_VERSION:raise ValueError('Canonical review required')
 c.execute(PROFILE_DDL)
 payload={key:checked.get(key) for key in ('primary_sector','rationale','evidence_id','source_url','evidence_quote','technology_tags','taxonomy_version')}
 digest=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
 c.execute('''INSERT INTO company_sector_profile_versions(company_id,input_hash,primary_sector,technology_tags,rationale,
 evidence_id,source_url,evidence_quote,taxonomy_version) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
 ON CONFLICT(company_id,input_hash) DO NOTHING''',(company_id,digest,checked['primary_sector'],checked.get('technology_tags',[]),
 checked['rationale'],checked['evidence_id'],checked['source_url'],checked['evidence_quote'],checked['taxonomy_version']))
 return c.execute('SELECT * FROM company_sector_profile_versions WHERE company_id=%s AND input_hash=%s',(company_id,digest)).fetchone()

def effective_sector(c,company_id):
 if c.execute("SELECT to_regclass('company_sector_profile_versions') present").fetchone()['present']:
  row=c.execute('SELECT * FROM company_sector_profile_versions WHERE company_id=%s ORDER BY id DESC LIMIT 1',(company_id,)).fetchone()
  if row:return {**row,'sector_label':PROFILE_LABELS[row['primary_sector']]}
 row=c.execute('SELECT * FROM company_sector_classifications WHERE company_id=%s',(company_id,)).fetchone()
 return {**row,'sector_label':LABELS.get(row['primary_sector'])} if row else None
