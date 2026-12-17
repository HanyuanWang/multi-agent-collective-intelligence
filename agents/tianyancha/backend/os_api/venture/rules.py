"""Explainable screening; unknown provider fields remain unknown."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
import re

TOPICS = {
    'AI Agent': ('ai agent', '智能体', 'agentic'),
    'RSI及模型自进化': ('模型自进化', 'recursive self-improvement', '递归自我改进'),
    'AI Coding': ('ai coding', '代码生成', '编程助手'),
    '具身智能/VLA和机器人': ('具身智能', '机器人', 'vision-language-action', 'vla'),
    'AI for Science': ('ai for science', '科学智能', 'ai制药'),
    'AI芯片及基础设施': ('ai芯片', '人工智能芯片', '推理加速', '智算'),
    '企业级AI应用': ('企业级ai', '企业智能', '人工智能', '大模型'),
    '医疗AI': ('医疗ai', '医学人工智能', '智能诊断'),
    '金融AI': ('金融ai', '金融大模型'),
}
EARLY_ROUNDS = ('种子轮', '天使轮', 'Pre-A轮', 'A轮')

def screen(company, latest_event=None, *, today=None, max_age_years=10,
           early_rounds=EARLY_ROUNDS, window_days=30):
    if not 0 <= max_age_years <= 100 or window_days not in (7, 30, 90):
        raise ValueError('Invalid screening thresholds')
    today = today or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    event = latest_event or {}
    text = ' '.join(str(company.get(k) or '') for k in
                    ('industry', 'technology_route', 'product', 'description')).casefold()
    topics = [topic for topic, terms in TOPICS.items() if any(
        (re.search(r'(?<![a-z])' + re.escape(term) + r'(?![a-z])', text)
         if term.isascii() else term in text) for term in terms)]
    def parsed(value):
        try:
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            return date.fromisoformat(value) if isinstance(value, str) else None
        except ValueError:
            return None
    founded = parsed(company.get('founded_on'))
    financed = parsed(event.get('financing_date'))
    progress = parsed(company.get('progress_date')) if company.get('progress_source_url') else None
    recent_dates = [value for value in (financed, progress) if value is not None]
    checks = {
        'ai_related': bool(topics),
        'young_company': None if founded is None else
            0 <= (today - founded).days / 365.2425 <= max_age_years,
        'early_round': None if not event.get('financing_round') else
            event['financing_round'] in early_rounds,
        'operating_normally': None if not company.get('operating_status') else
            company['operating_status'] in ('存续', '在业', '正常', '开业'),
        'product_described': bool(company.get('product') or company.get('description')),
        'recent_signal': None if not recent_dates else
            any(0 <= (today - value).days <= window_days for value in recent_dates),
    }
    return {'topics': topics, 'checks': checks,
            'eligible': all(value is True for value in checks.values()),
            'missing_checks': [key for key, value in checks.items() if value is None]}

def classify_result(company, event, *, existed_before_run, event_changed, today=None, **filters):
    """Run membership must come from a persisted pre-run snapshot, never name matching."""
    assessment=screen(company,event,today=today,**filters)
    if not assessment['topics']:
        return {**assessment,'category':None}
    category=None
    if event and event_changed:
        if existed_before_run:
            category='existing_company_financing_update'
        else:
            value=event.get('financing_date')
            try:
                when=value if type(value) is date else date.fromisoformat(value)
                current=today or datetime.now(ZoneInfo('Asia/Shanghai')).date()
                if 0 <= (current-when).days <= filters.get('window_days',30):
                    category='recent_new_financing_company'
            except (TypeError,ValueError):
                pass
    if category is None and not existed_before_run and (not event or not event.get('financing_date') or not event.get('financing_round')):
        category='new_ai_project_incomplete_financing'
    return {**assessment,'category':category}
