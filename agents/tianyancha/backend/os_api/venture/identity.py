"""Exact identifier resolution. Name strings never establish identity."""

class IdentityConflict(ValueError):
    pass

def resolve_company(connection, *, company_id=None, credit_code=None, tianyancha_id=None):
    matches = set()
    if company_id:
        row = connection.execute('SELECT id FROM companies WHERE id=%s', (company_id,)).fetchone()
        if not row:
            raise IdentityConflict('Existing company_id was not found')
        matches.add(row['id'])
    for kind, value in (('credit_code', credit_code), ('tianyancha_id', tianyancha_id)):
        if value:
            rows = connection.execute(
                'SELECT company_id FROM venture_company_identifiers '
                'WHERE identifier_kind=%s AND identifier_value=%s',
                (kind, str(value).strip()),
            ).fetchall()
            matches.update(row['company_id'] for row in rows)
    if len(matches) > 1:
        raise IdentityConflict('Identifiers point to different companies; manual review required')
    return next(iter(matches), None)
