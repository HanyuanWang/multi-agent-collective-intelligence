"""Company-specific source priority backed by reviewed, exact identity evidence."""
DDL = '''CREATE TABLE IF NOT EXISTS company_profile_source_reviews(
 company_id uuid REFERENCES companies(id),account_id text REFERENCES source_accounts(id),
 source_role text NOT NULL CHECK(source_role IN ('official','founder','researcher','product_team_report','industry_report')),
 evidence_note_id text NOT NULL REFERENCES raw_notes(note_id),evidence_quote text NOT NULL,
 reviewed_by text NOT NULL CHECK(length(trim(reviewed_by))>0),
 reviewed_at timestamptz NOT NULL DEFAULT now(),revoked_at timestamptz,
 PRIMARY KEY(company_id,account_id));'''
RANK = {'official':0,'founder':1,'researcher':2,'product_team_report':3,'industry_report':4}
ATTRIBUTION = {'official':'OFFICIAL_DISCLOSURE','founder':'FOUNDER_DISCLOSURE'}


def validated_review(row):
    # Self-claims in account bios are never automatically promoted to verified.
    if row.get('revoked_at') or not (row.get('reviewed_by') or '').strip():
        return None
    quote=row.get('evidence_quote')
    if not isinstance(quote,str) or len(quote.strip())<3 or quote not in (row.get('body') or ''):
        return None
    if row.get('source_account_id')!=row.get('account_id') or row.get('source_role') not in RANK:
        return None
    return {'priority':RANK[row['source_role']],
            'attribution':ATTRIBUTION.get(row['source_role']),
            'identity_evidence_note_id':row['evidence_note_id'],
            'identity_evidence_quote':quote,'reviewed_by':row['reviewed_by']}


def load_reviews(c,company_id):
    if not c.execute("select to_regclass('company_profile_source_reviews') present").fetchone()['present']:
        return {}
    rows=c.execute('''select r.*,n.body,n.source_account_id from company_profile_source_reviews r
        join raw_notes n on n.note_id=r.evidence_note_id where r.company_id=%s and r.revoked_at is null''',
        (company_id,)).fetchall()
    return {row['account_id']:review for row in rows if (review:=validated_review(row))}
