from pathlib import Path
p=Path('D:/YanXu/investment-agent/xiaohongshu-intelligence/lead_admission.py');t=p.read_text(encoding='utf-8')
t=t.replace('from psycopg.types.json import Jsonb','import pg_store\nfrom psycopg.types.json import Jsonb')
t=t.replace("def assess(result,body):\n if result.get('category')", "def assess(result,body):\n if not isinstance(result,dict) or result.get('category') in ['unreviewed','uncertain']:return 'pending_extraction','尚待具体主体和事件复核',[]\n if result.get('category')")
t=t.replace("  if fields.get('event_date_text')", "  currency=fields.get('currency');signature=money_signature(paragraph)\n  currencies={'美元':'USD','USD':'USD','人民币':'CNY','RMB':'CNY','CNY':'CNY'}\n  if currency and currency not in paragraph and (not signature or signature[1]!=currencies.get(currency)):continue\n  if fields.get('event_date_text')")
p.write_text(t,encoding='utf-8')