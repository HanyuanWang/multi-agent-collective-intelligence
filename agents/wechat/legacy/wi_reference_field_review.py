"""Append-only, source-bound local field reviews; never upgrades a composite claim."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_research_quality import _source_proof, PRIMARY, OUTCOMES
from wi_verification_policy import PUBLIC_VALUE_KEYS,require_independent,source_edge,require_explicit_nondisclosure

VERSION = "reference-field-review-1"
MAX_REVIEWS = 500
CONFIRMED = {"PRIMARY_DISCLOSURE_CONFIRMED", "INDEPENDENTLY_CORROBORATED"}
KINDS = {"REPORTED_DISCLOSURE", "OBJECTIVE_CANDIDATE", "AUTHOR_OPINION", "FORECAST", "INFERENCE", "UNVERIFIED_EXCERPT"}

def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def _json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)

def _text(value,name,limit,empty=False):
    if not isinstance(value,str) or len(value)>limit or (not empty and not value.strip()) or "\x00" in value:
        raise ValueError("Invalid "+name)
    return value

def _location(value):
    if not isinstance(value,dict): raise ValueError("Anchor location must be an object")
    for k in ("paragraph_id","quote_sha256","paragraph_sha256","article_content_hash"):
        if not isinstance(value.get(k),str) or not value[k]: raise ValueError("Missing anchor "+k)
    for k in ("character_start","character_end","article_version"):
        if type(value.get(k)) is not int: raise ValueError("Missing integer anchor "+k)
    if value["character_start"]<0 or value["character_end"]<=value["character_start"]:
        raise ValueError("Invalid original character range")
    return value

def _validate_anchor(anchor,body,paragraphs,evidence_id):
    """Exact immutable-body verification, shared by import and public read."""
    loc=_location(anchor.get("evidence_location"))
    quote=_text(anchor.get("original_evidence"),"original evidence",2000)
    if anchor["article_version"]!=loc["article_version"]: raise ValueError("Anchor version mismatch")
    paragraph=next((p for p in paragraphs if p["id"]==loc["paragraph_id"]),None)
    if not paragraph: raise ValueError("Original paragraph missing")
    if re.fullmatch(r"h[1-6]|heading|title|nav|navigation|footer",paragraph["kind"],re.I):
        raise ValueError("Heading/navigation is not body evidence")
    if paragraph["text"][loc["character_start"]:loc["character_end"]]!=quote:
        raise ValueError("Immutable original quote/range mismatch")
    if _sha(quote)!=loc["quote_sha256"] or _sha(paragraph["text"])!=loc["paragraph_sha256"]:
        raise ValueError("Immutable original quote/paragraph hash mismatch")
    if body.get("content_hash")!=loc["article_content_hash"]:
        raise ValueError("Immutable article content hash mismatch")
    if evidence_id.startswith("ref:"):
        expected=f"ref:{anchor['article_id']}:{anchor['article_version']}:{_sha(paragraph['id']+chr(10)+quote)[:20]}"
        if expected!=evidence_id: raise ValueError("Reference identity hash mismatch")
    return anchor

def _load_anchor(conn,evidence_id,lock_current=False):
    # Import lazily: retrieval calls load_field_reviews after it validates its own result.
    from wi_reference_retrieval import _candidate_sql,_body,_paragraphs,_claim_rows
    _text(evidence_id,"evidence id",150)
    if evidence_id.startswith("ref:"):
        saved=conn.execute("SELECT * FROM reference_evidence WHERE evidence_id=%s",(evidence_id,)).fetchone()
        if not saved: raise LookupError("Persisted reference anchor missing")
        anchor={"evidence_id":evidence_id,"article_id":saved["article_id"],"article_version":saved["article_version"],
                "original_evidence":saved["evidence_excerpt"],"evidence_location":saved["evidence_location"],"source_url":saved["source_url"]}
        if saved["content_sha256"]!=_sha(anchor["original_evidence"]):
            raise ValueError("Persisted reference quote hash mismatch")
        payload=saved.get("payload") or {}
        for key in ("article_id","article_version","evidence_location"):
            if payload.get(key)!=anchor[key]:raise ValueError("Persisted reference payload mismatch")
        if (payload.get("original_evidence") or payload.get("evidence_excerpt"))!=anchor["original_evidence"]:
            raise ValueError("Persisted reference payload quote mismatch")
    else:
        saved=conn.execute("SELECT * FROM cq_active_claims WHERE research_id=%s",(evidence_id,)).fetchone()
        if not saved: raise LookupError("Active immutable claim anchor missing")
        anchor={"evidence_id":evidence_id,**{k:saved[k] for k in ("article_id","article_version","original_evidence","evidence_location","source_url")}}
    if lock_current:
        current=conn.execute("SELECT version FROM articles WHERE id=%s FOR SHARE",(anchor["article_id"],)).fetchone()
        if not current or current["version"]!=anchor["article_version"]:raise LookupError("Current article version changed")
    sql,args=_candidate_sql({},{"terms":[]},article_id=anchor["article_id"])
    rows=conn.execute(sql,args).fetchall()
    if not rows or rows[0]["source_version"]!=anchor["article_version"]:
        raise LookupError("Current available article version does not match")
    row=rows[0]; body=_body(conn,row); claims,veto=_claim_rows(conn,row)
    if any(q and q in anchor["original_evidence"] for q in veto):
        raise LookupError("Original quote is quarantined")
    if not evidence_id.startswith("ref:") and not any(q["research_id"]==evidence_id for q in claims):
        raise LookupError("Claim fails active observation/quality checks")
    paragraphs=_paragraphs(body)
    p=next((p for p in paragraphs if p["id"]==anchor["evidence_location"].get("paragraph_id")),None)
    if p and any(q and q in p["text"] for q in veto):raise LookupError("Paragraph is quarantined")
    return _validate_anchor(anchor,body,paragraphs,evidence_id)

def _prepare_review(conn,review):
    if not isinstance(review,dict):raise ValueError("Review must be an object")
    anchor=_load_anchor(conn,review.get("evidence_id"),lock_current=True)
    for key in ("article_id","article_version","original_evidence"):
        if review.get(key)!=anchor[key]:raise ValueError("Review does not bind original "+key)
    supplied=_location(review.get("evidence_location"))
    for key in ("paragraph_id","character_start","character_end","quote_sha256","paragraph_sha256","article_version","article_content_hash"):
        if supplied[key]!=anchor["evidence_location"][key]:raise ValueError("Review anchor mismatch: "+key)
    name=_text(review.get("field_name"),"field name",100)
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+",name):raise ValueError("Field name must be a stable identifier")
    quote=_text(review.get("field_quote"),"field quote",400)
    original=anchor["original_evidence"]
    if quote not in original:raise ValueError("Field quote must be exact original substring")
    # Explicit offset disambiguates repeated literals. Otherwise reject ambiguous matches.
    offset=review.get("field_character_start")
    if offset is None:
        if original.count(quote)!=1:raise ValueError("Ambiguous field quote requires field_character_start")
        offset=original.index(quote)
    if type(offset) is not int or offset<0 or original[offset:offset+len(quote)]!=quote:
        raise ValueError("Invalid field quote character range")
    if "original_value" not in review or "reviewed_value" not in review:
        raise ValueError("Both original_value and reviewed_value are required")
    for key in ("original_value","reviewed_value"):
        if len(_json(review[key]))>2000:raise ValueError("Oversized field value")
    outcome=review.get("outcome")
    if outcome not in OUTCOMES:raise ValueError("Unsupported local outcome")
    kind=review.get("claim_kind","UNVERIFIED_EXCERPT")
    if kind not in KINDS:raise ValueError("Unsupported field claim kind")
    reason=_text(review.get("reason"),"reason",2000)
    uncovered=_text(review.get("uncovered_scope"),"uncovered scope",2000)
    comparison=review.get("comparison") or {}
    if not isinstance(comparison,dict) or len(_json(comparison))>5000:raise ValueError("Invalid comparison")
    raw_edges=review.get("external_evidence") or []
    if not isinstance(raw_edges,list) or len(raw_edges)>8:raise ValueError("At most 8 sources per field")
    edges=[]
    for edge in raw_edges:
        if not isinstance(edge,dict) or not isinstance(edge.get("source"),dict):raise ValueError("Malformed source evidence")
        source=_source_proof(edge["source"],edge)
        _text(edge.get("quote",""),"external quote",1200,empty=source.get("access_status")!="READ")
        group=_text(edge.get("independence_group",""),"independence group",200,empty=True)
        why=_text(edge.get("reason"),"external reason",2000)
        loc=edge.get("location") or {}
        if len(_json(loc))>4000:raise ValueError("Oversized external location")
        edges.append({"source":source,"quote":edge.get("quote",""),"location":loc,
                      "relation":edge["relation"],"independence_group":group,"reason":why})
    reads=[e for e in edges if e["source"].get("access_status")=="READ" and e["source"].get("source_type") in PRIMARY]
    if outcome not in {"UNVERIFIED","ACCESS_FAILED"}:
        if comparison.get("scope_compatible") is not True or not comparison.get("reason"):
            raise ValueError("Confirmed/conflicting field requires explicit comparable scope")
        relation="CONFLICTS" if outcome=="CONFLICT" else "SUPPORTS"
        relevant=[e for e in reads if e["relation"]==relation]
        if not relevant:raise ValueError("Outcome requires READ primary evidence with "+relation)
        if outcome in CONFIRMED and kind in {"AUTHOR_OPINION","FORECAST","INFERENCE","UNVERIFIED_EXCERPT"}:
            raise ValueError("Opinion/forecast/inference/unclassified field cannot become verified fact")
        if outcome=="OPINION_ATTRIBUTED" and kind not in {"AUTHOR_OPINION","INFERENCE"}:
            raise ValueError("Attributed opinion requires opinion/inference kind")
        if outcome=="FORECAST_SOURCE_CONFIRMED" and kind!="FORECAST":
            raise ValueError("Forecast confirmation requires forecast kind")
        if outcome=="CONFLICT" and review["original_value"]==review["reviewed_value"]:
            raise ValueError("Conflict must preserve a distinct reviewed value")
        if outcome=="INDEPENDENTLY_CORROBORATED":
            require_independent([source_edge(e['source'],e) for e in relevant],comparison.get('independence_reason'))
    require_explicit_nondisclosure(review["reviewed_value"],[source_edge(e["source"],e) for e in edges],'CONFLICTS' if outcome=='CONFLICT' else 'SUPPORTS')
    start=anchor["evidence_location"]["character_start"]+offset
    location={**anchor["evidence_location"],"character_start":start,"character_end":start+len(quote),
              "quote_sha256":_sha(quote)}
    key=_sha(_json([anchor["evidence_id"],anchor["article_version"],name,offset,quote]))
    if review.get("review_key") and review["review_key"]!=key:raise ValueError("Computed review key mismatch")
    return {**anchor,"review_key":key,"field_name":name,"field_quote":quote,"field_location":location,
            "original_value":review["original_value"],"reviewed_value":review["reviewed_value"],
            "outcome":outcome,"claim_kind":kind,"reason":reason,"uncovered_scope":uncovered,
            "comparison":comparison,"external_evidence":edges}

def import_packet(packet_path):
    path=Path(packet_path).resolve();raw=path.read_bytes()
    if len(raw)>25000000:raise ValueError("Packet too large")
    packet=json.loads(raw.decode("utf-8-sig"))
    if packet.get("schema_version")!=VERSION:raise ValueError("Unsupported field packet")
    reviews=packet.get("reviews")
    if not isinstance(reviews,list) or not 1<=len(reviews)<=MAX_REVIEWS:raise ValueError("Invalid field review count")
    batch=_text(packet.get("batch_id"),"batch id",180)
    phash=hashlib.sha256(raw).hexdigest();iid=_sha("reference-field-import:"+phash)[:32]
    with db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",("reference-field:"+phash,))
        old=conn.execute("SELECT receipt FROM reference_field_review_imports WHERE packet_hash=%s",(phash,)).fetchone()
        if old:return {**old["receipt"],"idempotent_replay":True}
        prepared=[_prepare_review(conn,r) for r in reviews]
        keys=[r["review_key"] for r in prepared]
        if len(keys)!=len(set(keys)):raise ValueError("Duplicate field review key in packet")
        ids=[_sha(iid+":"+key)[:32] for key in keys]
        receipt={"import_id":iid,"packet_hash":phash,"review_count":len(ids),"review_ids":ids,
                 "external_evidence_count":sum(len(r["external_evidence"]) for r in prepared),
                 "whole_claim_status_changed":False,"idempotent_replay":False}
        conn.execute("INSERT INTO reference_field_review_imports(id,packet_hash,source_path,batch_id,review_count,receipt) VALUES(%s,%s,%s,%s,%s,%s)",
                     (iid,phash,str(path),batch,len(ids),db.Jsonb(receipt)))
        for rid,r in zip(ids,prepared):
            conn.execute("""INSERT INTO reference_field_reviews(id,import_id,review_key,evidence_id,article_id,article_version,source_url,
              original_evidence,anchor_location,field_name,field_quote,field_location,original_value,reviewed_value,
              outcome,claim_kind,reason,uncovered_scope,comparison) VALUES("""+",".join(["%s"]*19)+")",
              (rid,iid,r["review_key"],r["evidence_id"],r["article_id"],r["article_version"],r["source_url"],
               r["original_evidence"],db.Jsonb(r["evidence_location"]),r["field_name"],r["field_quote"],db.Jsonb(r["field_location"]),
               db.Jsonb(r["original_value"]),db.Jsonb(r["reviewed_value"]),r["outcome"],r["claim_kind"],r["reason"],r["uncovered_scope"],db.Jsonb(r["comparison"])))
            for i,e in enumerate(r["external_evidence"]):
                conn.execute("""INSERT INTO reference_field_review_evidence(id,review_id,source,quote,location,relation,independence_group,reason)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (_sha(rid+":"+str(i))[:32],rid,db.Jsonb(e["source"]),e["quote"],db.Jsonb(e["location"]),e["relation"],e["independence_group"],e["reason"]))
    return receipt

VALUE_KEYS=PUBLIC_VALUE_KEYS
def _public_value(value,depth=0):
    if depth>3:return None
    if value is None or isinstance(value,(bool,int,float)):return value
    if isinstance(value,str):return value[:400]
    if isinstance(value,list):return [_public_value(x,depth+1) for x in value[:20]]
    if isinstance(value,dict):return {k:_public_value(v,depth+1) for k,v in value.items() if k in VALUE_KEYS}
    return None

def load_field_reviews(conn,evidence_id):
    """Bounded public projection; never returns raw receipts, filesystem paths or full source text."""
    if not conn.execute("SELECT to_regclass('reference_field_reviews') AS name").fetchone()["name"]:return []
    try:anchor=_load_anchor(conn,evidence_id)
    except (ValueError,LookupError):return []
    rows=conn.execute("""SELECT * FROM (
      SELECT DISTINCT ON (review_key) id,evidence_id,article_id,article_version,field_name,field_quote,field_location,
      original_value,reviewed_value,outcome,reason,uncovered_scope,created_at,original_evidence,anchor_location
      FROM reference_field_reviews WHERE evidence_id=%s ORDER BY review_key,created_at DESC,id DESC
      ) latest ORDER BY created_at DESC,id DESC LIMIT 50""",(evidence_id,)).fetchall()
    from wi_reference_retrieval import safe_url,_public_location
    result=[]
    for r in rows:
        if (r["article_id"]!=anchor["article_id"] or r["article_version"]!=anchor["article_version"]
            or r["original_evidence"]!=anchor["original_evidence"] or r["anchor_location"]!=anchor["evidence_location"]):continue
        edges=conn.execute("""SELECT source->>'url' url,source->>'title' title,source->>'source_type' source_type,
          source->>'access_status' access_status,quote,location,relation FROM reference_field_review_evidence WHERE review_id=%s ORDER BY id LIMIT 8""",(r["id"],)).fetchall()
        public_edges=[{"url":safe_url(e["url"]),"title":str(e["title"] or "")[:240],"source_type":str(e["source_type"] or "")[:80],
                       "relation":e["relation"],"access_status":e["access_status"],"quote":e["quote"][:400],"location":_public_location(e["location"])} for e in edges]
        result.append({"review_id":r["id"],"evidence_id":r["evidence_id"],"field_name":r["field_name"],
          "field_scope":"FIELD_ONLY","outcome":r["outcome"],"original_value":_public_value(r["original_value"]),"reviewed_value":_public_value(r["reviewed_value"]),
          "conclusion":r["reason"][:1200],"uncovered_scope":r["uncovered_scope"][:1200],"original_evidence":r["field_quote"][:400],
          "original_location":_public_location(r["field_location"]),"external_sources":public_edges,"reviewed_at":str(r["created_at"]),
          "whole_claim_confirmed":False})
    return result

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("packet");args=parser.parse_args()
    print(json.dumps(import_packet(args.packet),ensure_ascii=False))
