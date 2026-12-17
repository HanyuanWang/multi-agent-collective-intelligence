"""手动过一次元宝风控验证：打开有界面的浏览器，完成腾讯验证后回车，cookie 存进自动检索用的同一 profile。"""
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parent
sys.path.insert(0, str(CORE / 'test-deps'))
from playwright.sync_api import sync_playwright  # noqa: E402

PROFILE = CORE / 'runtime' / 'yuanbao-browser' / 'profile'
PROFILE.mkdir(parents=True, exist_ok=True)
CHROME = str(next(Path(r'C:\Users\23597\AppData\Local\ms-playwright\chromium-1243').rglob('chrome.exe')))
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
START = 'https://so.qq.com/isearch?tab=weixin_article&query=%E8%9E%8D%E8%B5%84'

print('=' * 60)
print('元宝风控解除工具')
print('=' * 60)
print('即将打开浏览器窗口。请在里面完成腾讯验证（拖动滑块 / 输入验证码），')
print('确认能看到公众号搜索结果列表后，回到这个窗口按回车。')
print()

with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(
        str(PROFILE), executable_path=CHROME, headless=False,
        user_agent=UA, viewport={'width': 1366, 'height': 900}, locale='zh-CN',
        args=['--disable-blink-features=AutomationControlled', '--lang=zh-CN'],
    )
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    try:
        page.goto(START, wait_until='domcontentloaded', timeout=60000)
    except Exception as exc:
        print('打开页面出错（可继续在窗口里手动操作）：', exc)
    try:
        input('完成验证后按回车保存... ')
    except EOFError:
        pass
    ctx.close()

print('已保存到:', PROFILE)
print('回到工作台重新点「开始 / 继续元宝自动检索」即可。')
