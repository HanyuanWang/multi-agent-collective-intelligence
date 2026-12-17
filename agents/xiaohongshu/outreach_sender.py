"""outreach_sender.py — 项目触达中心的全自动私信发送通道。

边界声明（必须与 README / capabilities 一致，不得模糊）：
  · 小红书没有面向第三方的私信发送 API，本项目也不接入任何第三方发送服务。
  · 唯一通道是「本机专用 Chrome」：用户在 --remote-debugging-port=9228 的独立
    profile 里正常登录一次，本模块通过 CDP 驱动同一个可见页面完成
    「打开主页 → 点私信 → 填入文案 → 点发送」。
  · 不读取、不导出、不保存任何 Cookie / localStorage / 登录凭据；
    身份只取主页 URL 里的 user id 与页面可见昵称。
  · 不绕过验证码、不伪造 UA、不并发刷屏。遇到验证码 / 登录失效 / 风控页面
    立刻中断并抛 SendBlocked，由上层记成失败，绝不重试硬闯。
  · 节奏由上层按「日上限 + 最小间隔」控制，本模块只做单条发送。

失败码：
  BROWSER_DISCONNECTED   专用浏览器没开
  LOGIN_REQUIRED         专用浏览器没登录
  CAPTCHA_OR_SECURITY    出现验证码 / 风控
  NO_DM_BUTTON           对方未开放私信（或页面结构变化）
  NO_CHAT_INPUT          打开会话后找不到输入框
  EMPTY_INPUT            文案没填进去
  NO_SEND_TRIGGER        找不到发送按钮
  SEND_UNVERIFIED        点了发送但会话里看不到这条消息
"""
from __future__ import annotations

import json
import random
import re
import time
import urllib.parse
import urllib.request

import browser_cdp

PROFILE_URL = "https://www.xiaohongshu.com/user/profile/%s"
CHAT_URL = "https://www.xiaohongshu.com/chat?openUid=%s"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SEND_TIMEOUT = 20.0
LOGIN_RENDER_WAIT = 8.0


class SendBlocked(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(code + (": " + detail if detail else ""))


# ---------------------------------------------------------------------------
# 浏览器 / 登录身份
# ---------------------------------------------------------------------------

def _list_tabs():
    try:
        with _OPENER.open(browser_cdp.BASE + "/json/list", timeout=8) as r:
            return json.load(r)
    except Exception as exc:
        raise SendBlocked("BROWSER_DISCONNECTED",
                          "专用浏览器未启动（%s）。请先运行 Open-Agent-Browser.ps1 并登录。"
                          % type(exc).__name__)


def _pick_tab():
    tabs = [t for t in _list_tabs()
            if t.get("type") == "page"
            and urllib.parse.urlsplit(t.get("url", "")).hostname == "www.xiaohongshu.com"]
    if not tabs:
        # 只有国际站 rednote 的页面 = 走了境外代理，这不是"没登录"，重启也修不好登录态
        redirected = [t for t in _list_tabs()
                      if t.get("type") == "page"
                      and urllib.parse.urlsplit(t.get("url", "")).hostname == "www.rednote.com"]
        if redirected:
            raise SendBlocked("REGION_REDIRECT",
                              "专用浏览器落到了国际站 rednote.com（境外出口 IP），"
                              "与国内站登录态不通用")
        raise SendBlocked("PAGE_NOT_READY", "专用浏览器里还没有小红书页面（新窗口可能仍在加载）")
    for t in tabs:
        path = urllib.parse.urlsplit(t.get("url", "")).path
        if any(x in path for x in ("/captcha", "/website-login", "/security")):
            raise SendBlocked("CAPTCHA_OR_SECURITY", "存在待处理的验证页面，请先人工完成")
    tabs.sort(key=lambda t: 0 if urllib.parse.urlsplit(t.get("url", "")).path
              in ("/", "/explore", "/livelist") else 1)
    return tabs[0]


_JS_ME_LINK = """(()=>{
  // 导航栏「我」在新版不一定是 <a>，可能是 li/div/span 包着文字，
  // 所以先按文字找到可见节点，再向上/向下取带 /user/profile/ 的链接。
  const vis=e=>e&&e.getClientRects().length>0;
  const hits=[...document.querySelectorAll('a,li,div,span')]
    .filter(x=>vis(x)&&(x.innerText||'').trim()==='我');
  for(const h of hits){
    const a=h.closest('a[href*="/user/profile/"]')||h.querySelector('a[href*="/user/profile/"]');
    if(a)return a.getAttribute('href');
    if(h.tagName==='A'&&(h.getAttribute('href')||'').includes('/user/profile/'))
      return h.getAttribute('href');
  }
  return null;
})()"""

_JS_NICK = """(()=>{
  const sels=['.user-name','.user-nickname','.user-info .name','h1','.info .name'];
  for(const s of sels){const e=document.querySelector(s);
    if(e&&(e.innerText||'').trim())return e.innerText.trim();}
  return null;
})()"""


_FRIENDLY = {
    "disconnected": "专用浏览器未启动或已关闭。先运行 Open-Agent-Browser.ps1，"
                    "在里面正常登录小红书一次，再回来接入。",
    "login_required": "专用浏览器里没有已登录的小红书页面，请先在窗口里正常登录。",
    "region_redirect": "专用浏览器走了境外出口，小红书把页面跳到了国际站 rednote.com，"
                       "两站登录态不通用。已自动改为直连重启，重启后再试一次。",
    "verify_required": "专用浏览器里有待处理的验证码/安全验证，请在窗口里人工完成后再发。",
}


# ---------------------------------------------------------------------------
# 自动拉起专用浏览器（点击发送时不需要人工先去开窗口）
# ---------------------------------------------------------------------------

def cdp_alive(timeout: float = 2.0) -> bool:
    """CDP 端口是否已就绪。只探 loopback，不走系统代理。"""
    try:
        with _OPENER.open(browser_cdp.BASE + "/json/version", timeout=timeout) as r:
            return bool(json.load(r).get("webSocketDebuggerUrl"))
    except Exception:
        return False


def ensure_browser(wait_sec: float = 35.0):
    """确认专用 Chrome 在跑；没开就按原 profile 拉起并等 CDP 就绪。

    只启动浏览器进程：不复制 profile、不杀已有进程、不读任何 Cookie。
    返回 {launched, ready, waited_sec, detail}。
    """
    if cdp_alive():
        return {"launched": False, "ready": True, "waited_sec": 0.0,
                "detail": "专用浏览器已在运行"}
    launched, detail = False, ""
    try:
        import browser_reconnect
        launched = bool(browser_reconnect.launch_original_browser())
    except Exception as exc:                      # 启动器缺失/Chrome 路径不对
        detail = "%s: %s" % (type(exc).__name__, str(exc)[:160])
    started = time.time()
    deadline = started + max(5.0, float(wait_sec or 0))
    while time.time() < deadline:
        if cdp_alive(timeout=1.5):
            return {"launched": launched, "ready": True,
                    "waited_sec": round(time.time() - started, 1),
                    "detail": "已自动拉起专用浏览器（沿用原登录 profile）"
                              if launched else "专用浏览器已就绪"}
        time.sleep(0.8)
    return {"launched": launched, "ready": False,
            "waited_sec": round(time.time() - started, 1),
            "detail": detail or "拉起后仍未就绪：可能被安全策略拦截，"
                                "或专用 Chrome 启动较慢，可稍后重试"}


def bring_to_front():
    """把专用浏览器窗口提到最前（登录/验证时需要用户看见）。失败不影响主流程。"""
    try:
        with _OPENER.open(browser_cdp.BASE + "/json/list", timeout=5) as r:
            tabs = [t for t in json.load(r) if t.get("type") == "page"]
        if not tabs:
            return False
        c = browser_cdp.CDP(tabs[0])     # 复用已有标签页，不新开也不关闭
    except Exception:
        return False
    try:
        c.call("Page.bringToFront")
        return True
    except Exception:
        return False
    finally:
        try:
            c.detach()
        except Exception:
            pass


def restart_direct(wait_sec: float = 40.0):
    """落到国际站时纠正出口：关掉当前专用浏览器，用直连参数重新拉起。

    只操作独立 profile（runtime/browser-profile）+ 独立端口 9228 的专用实例，
    不碰用户日常浏览器。关实例用 CDP Browser.close，不 taskkill 进程。
    """
    try:
        with _OPENER.open(browser_cdp.BASE + "/json/list", timeout=5) as r:
            tabs = [t for t in json.load(r) if t.get("type") == "page"]
        if tabs:
            c = browser_cdp.CDP(tabs[0])
            try:
                c.call("Browser.close")
            except Exception:
                pass                      # 实例关闭后 ws 立即断开，收不到回包是正常的
            finally:
                try:
                    c.detach()
                except Exception:
                    pass
    except Exception:
        pass
    deadline = time.time() + 12
    while time.time() < deadline:
        if not cdp_alive(timeout=1.0):
            break
        time.sleep(0.5)
    else:
        return {"launched": False, "ready": False, "waited_sec": 12.0,
                "detail": "旧实例未能在 12 秒内退出，请手动关闭专用浏览器窗口"}
    out = ensure_browser(wait_sec=wait_sec)
    out["restarted_direct"] = True
    return out


def probe_login(dry_run: bool = False, auto_launch: bool = False):
    """探测专用浏览器当前登录的是哪个账号。不写库。

    auto_launch=True 时，浏览器没开就先拉起来再探（点击发送时的默认行为）。
    """
    browser = None
    if auto_launch and not cdp_alive():
        browser = ensure_browser()
    st = browser_cdp.probe_manual_resume()
    if st.get("status") == "region_redirect":
        # 出口 IP 被判定为境外 → 自动用 --no-proxy-server 重启，再探一次
        fixed = restart_direct()
        browser = browser or fixed
        st = browser_cdp.probe_manual_resume()
    if st.get("status") != "ready":
        status = st.get("status") or "disconnected"
        reason = st.get("reason") or ""
        # 把底层英文 reason 归一到前端能读的中文状态
        if reason.startswith("LOGIN_REQUIRED"):
            status = "login_required"
        elif reason.startswith("REGION_REDIRECT"):
            status = "region_redirect"
        elif reason.startswith(("CAPTCHA", "ACCESS_RESTRICTED")):
            status = "verify_required"
        out = {"ok": False, "status": status,
               "detail": _FRIENDLY.get(status) or reason or "未探测到有效登录态"}
        if browser:
            out["browser"] = browser
        if browser and browser.get("ready") and status not in ("ready", "region_redirect"):
            bring_to_front()
            out["detail"] = ("专用浏览器已自动打开，但里面没有已登录的小红书页面。"
                             "请在弹出的浏览器窗口里登录一次，然后重新点发送。")
        return out
    try:
        tab = _pick_tab()
    except SendBlocked as exc:
        out = {"ok": False, "status": "page_not_ready",
               "detail": exc.detail or "专用浏览器页面还没加载好"}
        if browser:
            out["browser"] = browser
        return out
    c = browser_cdp.CDP(tab)
    try:
        href = c.evaluate(_JS_ME_LINK)
        if not href:
            # 刚拉起的窗口里 SPA 还没渲染完，先等一会儿再判定「没登录」
            deadline = time.time() + LOGIN_RENDER_WAIT
            while time.time() < deadline and not href:
                time.sleep(0.8)
                href = c.evaluate(_JS_ME_LINK)
        if not href:
            return {"ok": False, "status": "login_required",
                    "detail": "页面上找不到个人主页入口（未登录或页面未加载完）"}
        m = re.search(r"/user/profile/([0-9a-zA-Z]+)", href)
        if not m:
            return {"ok": False, "status": "login_required", "detail": "个人主页链接解析失败"}
        account_id = m.group(1)
        c.navigate(PROFILE_URL % account_id, wait_selector=".user-name, .user-info, h1")
        nickname = c.evaluate(_JS_NICK) or ""
        out = {"ok": True, "status": "ready", "account_id": account_id,
               "nickname": nickname, "profile_url": PROFILE_URL % account_id,
               "detail": "已读取当前登录账号（仅昵称与主页 id，未读取任何凭据）"}
        if browser:
            out["browser"] = browser
        return out
    finally:
        try:
            c.detach()          # 只断开调试连接，不关掉用户正在看的标签页
        except Exception:
            pass


def wait_login(wait_sec: float = 20.0, auto_launch: bool = False):
    """拉起浏览器后窗口/页面还在加载，轮询探测直到拿到登录身份或超时。

    只对「还没连上」「页面还没出来」这两种临时状态重试；
    真的没登录（页面上没有「我」的入口）立即返回，不让人白等。
    """
    r = probe_login(auto_launch=auto_launch)
    started = time.time()
    while (not r.get("ok")
           and r.get("status") in ("disconnected", "page_not_ready")
           and time.time() - started < max(3.0, float(wait_sec or 0))):
        time.sleep(1.5)
        r = probe_login()
    return r


# ---------------------------------------------------------------------------
# 单条发送
#
# 通道：直接开会话页 /chat?openUid=<uid>。
# 主页那个私信图标（<button class="xhs-user-im-btn">，纯图标没有文字）点完是
# 另开一个 chat 标签页，而且合成 click() 不生效，必须发真实鼠标事件；
# 直接开会话页少一次跳转，稳定得多。
# ---------------------------------------------------------------------------
_JS_FIND_CHAT_INPUT = """(()=>{
  const sels=['.xhs-im-input-bar-editor','[class*="im-input-bar"] [contenteditable="true"]',
    '[class*="im-input"] textarea','textarea','[contenteditable="true"]'];
  for(const s of sels){const list=document.querySelectorAll(s);
    for(const e of list){if(e.getClientRects().length&&!e.readOnly)return {sel:s,tag:e.tagName};}}
  return null;
})()"""

_JS_CHAT_HEADER = """(()=>{
  const h=document.querySelector('.xhs-im-chat-window__header');
  return h?(h.innerText||'').replace(/\\s+/g,' ').trim().slice(0,60):null;
})()"""

_JS_CHAT_HINT = """(()=>{
  const t=(document.body.innerText||'').replace(/\\s+/g,'');
  if(t.includes('只能发送1条消息'))return 'LIMIT_ONE_MESSAGE';
  if(t.includes('发送过于频繁')||t.includes('操作频繁'))return 'RATE_LIMITED';
  return null;
})()"""


def _click_at(c, rect):
    """真实鼠标点击：合成 click() 对小红书这类 React 面板常常不生效。"""
    c.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": rect["x"], "y": rect["y"]})
    time.sleep(0.2)
    c.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": rect["x"], "y": rect["y"],
                                        "button": "left", "clickCount": 1})
    c.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": rect["x"], "y": rect["y"],
                                        "button": "left", "clickCount": 1})


_JS_EDITOR_RECT = """(()=>{
  const e=document.querySelector('.xhs-im-input-bar-editor');
  if(!e)return null;
  e.scrollIntoView({block:'center'});
  const r=e.getBoundingClientRect();
  return {x:r.x+r.width/2,y:r.y+r.height/2};
})()"""

_JS_EDITOR_LEN = """(()=>{
  const e=document.querySelector('.xhs-im-input-bar-editor');
  return e?(e.innerText||'').length:0;
})()"""

_JS_MSG_STATE = """(()=>{
  const items=[...document.querySelectorAll('.xhs-im-msg-list .chat-item')];
  const last=items.length?((items[items.length-1].innerText||'').replace(/\\s+/g,'')):'';
  const ed=document.querySelector('.xhs-im-input-bar-editor');
  return {items:items.length,last:last.slice(0,80),editorLen:ed?(ed.innerText||'').length:0};
})()"""


def _press_enter(c):
    """回车发送：rawKeyDown + char 才是真实按键序列，只有 keyDown/keyUp 不触发。"""
    c.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Enter", "code": "Enter",
                                      "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
    c.call("Input.dispatchKeyEvent", {"type": "char", "key": "Enter", "code": "Enter",
                                      "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                                      "text": "\r", "unmodifiedText": "\r"})
    c.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter",
                                      "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})


def send_dm(account_id: str, text: str, dry_run: bool = False, auto_launch: bool = True):
    """给 account_id 这个小红书账号发一条私信。返回 dict；失败抛 SendBlocked。

    直接打开会话页 https://www.xiaohongshu.com/chat?openUid=<id>，
    比在主页点私信图标稳定（主页那个按钮点完是另开一个 chat 标签页）。
    auto_launch=True 时浏览器没开就先自动拉起（沿用原登录 profile）再发。
    """
    if not re.fullmatch(r"[0-9a-zA-Z]{6,32}", account_id or ""):
        raise SendBlocked("BAD_ACCOUNT_ID", "目标账号 id 不合法：%r" % account_id)
    body = (text or "").strip()
    if len(body) < 20:
        raise SendBlocked("EMPTY_MESSAGE", "消息内容过短，未发送")
    if len(body) > 900:
        raise SendBlocked("MESSAGE_TOO_LONG", "私信内容超过 900 字，未发送")

    url = CHAT_URL % account_id
    launched = None
    try:
        c = browser_cdp.CDP()          # 新开一个可见标签页
    except browser_cdp.BrowserBlocked as exc:
        if not auto_launch:
            raise SendBlocked("BROWSER_DISCONNECTED",
                              "专用浏览器未启动或已关闭，请先运行 Open-Agent-Browser.ps1 并登录") from exc
        launched = ensure_browser()
        if not launched.get("ready"):
            raise SendBlocked("BROWSER_DISCONNECTED",
                              "专用浏览器未启动，自动拉起失败：%s"
                              % (launched.get("detail") or "未知原因")) from exc
        try:
            c = browser_cdp.CDP()
        except Exception as exc2:
            raise SendBlocked("BROWSER_DISCONNECTED",
                              "已拉起专用浏览器但仍连不上 CDP（%s）"
                              % type(exc2).__name__) from exc2

    steps = ["自动拉起专用浏览器" if (launched and launched.get("launched")) else "浏览器已就绪"]
    try:
        try:
            c.navigate(url, wait_selector=".xhs-im-input-bar-editor, .xhs-im-chat-window")
        except browser_cdp.BrowserBlocked as exc:
            txt = str(exc)
            if txt.startswith("REGION_REDIRECT"):
                raise SendBlocked("REGION_REDIRECT",
                                  "页面被跳到国际站 rednote.com（境外出口 IP），"
                                  "与国内站登录态不通用") from exc
            if txt.startswith("LOGIN_REQUIRED"):
                raise SendBlocked("LOGIN_REQUIRED",
                                  "专用浏览器里没有已登录的小红书会话") from exc
            raise SendBlocked("CAPTCHA_OR_SECURITY", txt) from exc
        except TimeoutError as exc:
            raise SendBlocked("CHAT_TIMEOUT", "会话页加载超时（对方可能不可发起私信）") from exc
        steps.append("打开私信会话页")

        target = c.evaluate(_JS_CHAT_HEADER) or ""

        found = _wait_for(c, _JS_FIND_CHAT_INPUT, tries=24, gap=0.5)
        if not found:
            hint = c.evaluate(_JS_CHAT_HINT)
            if dry_run:
                return {"ok": False, "code": hint or "NO_CHAT_INPUT", "dry_run": True,
                        "target_nickname": target, "steps": steps}
            raise SendBlocked(hint or "NO_CHAT_INPUT",
                              "会话页找不到输入框，页面结构可能已变化" if not hint
                              else "对方限制：%s" % hint)
        steps.append("找到输入框:" + found["sel"])

        if dry_run:
            return {"ok": True, "code": "DRY_RUN_READY", "dry_run": True,
                    "target_nickname": target, "steps": steps,
                    "note": "已打通到输入框，未填入也未发送"}

        time.sleep(random.uniform(0.6, 1.4))
        # 聚焦编辑器 → 真实文本输入。execCommand 在富文本编辑器上常常只改 DOM、
        # 不触发 React 的 onChange，发送按钮就一直是「空消息」状态，点了也不发。
        er = c.evaluate(_JS_EDITOR_RECT)
        if er:
            _click_at(c, er)
        else:
            c.evaluate("(()=>{const e=document.querySelector('.xhs-im-input-bar-editor');"
                       "if(e)e.focus();return 1})()")
        time.sleep(0.4)
        c.call("Input.insertText", {"text": body})
        time.sleep(0.6)
        nlen = c.evaluate(_JS_EDITOR_LEN) or 0
        if nlen < min(10, len(body)):
            raise SendBlocked("EMPTY_INPUT", "文案没填进输入框（编辑器里只有 %s 字）" % nlen)
        steps.append("填入 %s 字" % nlen)

        before = (c.evaluate(_JS_MSG_STATE) or {}).get("items", 0)
        time.sleep(random.uniform(0.8, 1.4))
        _press_enter(c)                     # 输入框里回车即发送（按钮是图标，点击无响应）
        steps.append("回车发送")

        prefix = re.sub(r"\s+", "", body[:18])
        ok = False
        deadline = time.time() + SEND_TIMEOUT
        last = ""
        while time.time() < deadline:
            st = c.evaluate(_JS_MSG_STATE) or {}
            last = st.get("last") or ""
            if st.get("items", 0) > before and prefix in last:
                ok = True
                break
            time.sleep(1.0)
        if not ok:
            hint = c.evaluate(_JS_CHAT_HINT)
            raise SendBlocked(hint or "SEND_UNVERIFIED",
                              "对方限制：%s" % hint if hint
                              else "已按发送但会话列表里没出现这条消息（最后一条：%s）"
                                   % (last[:30] or "无"))
        steps.append("会话内已出现该消息")
        return {"ok": True, "code": "SENT_VERIFIED", "target_nickname": target,
                "account_id": account_id, "steps": steps,
                "chars": len(body), "sent_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    finally:
        try:
            c.close()
        except Exception:
            pass

def _wait_for(c, js, tries=40, gap=0.5):
    for _ in range(tries):
        v = c.evaluate(js)
        if v:
            return v
        time.sleep(gap)
    return None


if __name__ == "__main__":
    print(json.dumps(probe_login(), ensure_ascii=False))
