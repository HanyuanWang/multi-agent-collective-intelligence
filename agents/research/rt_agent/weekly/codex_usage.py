"""Parse provider-reported Codex usage, retaining recoverable transport warnings."""
import json

def read_usage(lines):
    completed=[];failures=[];recoverable=[];session_id=None;last_terminal=None;open_turn=False
    for raw in lines:
        try:event=json.loads(raw)
        except (ValueError,TypeError):continue
        kind=event.get('type')
        if kind=='thread.started':session_id=event.get('thread_id')
        if kind=='turn.started':
            if open_turn:failures.append('unclosed_previous_turn')
            open_turn=True;last_terminal=None
        if kind=='turn.completed':
            u=event.get('usage') or {}
            if all(isinstance(u.get(k),int) and not isinstance(u.get(k),bool) and u[k]>=0 for k in ('input_tokens','output_tokens')):
                completed.append(u);open_turn=False;last_terminal='completed'
            else:failures.append('completion_usage_missing')
        if kind=='turn.failed':failures.append(kind);last_terminal='failed';open_turn=False
        if kind=='error':
            if str(event.get('message','')).startswith('Reconnecting...'):recoverable.append(event['message'])
            else:failures.append('error')
    reliable=bool(completed) and not failures and not open_turn and last_terminal=='completed'
    return {'provider':'codex_chatgpt','session_id':session_id,'completed_turns':len(completed),
        'input_tokens':sum(x['input_tokens'] for x in completed) if reliable else None,
        'output_tokens':sum(x['output_tokens'] for x in completed) if reliable else None,
        'reported_partial_input_tokens':sum(x['input_tokens'] for x in completed) if completed else None,
        'reported_partial_output_tokens':sum(x['output_tokens'] for x in completed) if completed else None,
        'cached_input_tokens':sum(x.get('cached_input_tokens',0) or 0 for x in completed) if reliable else None,
        'cost':None,'currency':None,'cost_status':'not_reported_by_subscription_cli',
        'usage_status':'reported' if reliable else 'partial' if completed else 'unknown','errors':failures,
        'transport_warnings':recoverable,'usage_scope':'provider-reported completed turns; not independent billing reconciliation'}
