"""
Browser Agent — Среда умеет ходить в браузер и взаимодействовать.

Использует Playwright (бесплатно, opensource). Persistent profile
сохраняет логины — один раз залогинился в VK/Mail/что-угодно,
дальше Среда работает в этой сессии.

Если Playwright не установлен — функции возвращают понятную ошибку.

Использование:
    from core.browser_agent import browser_open, browser_extract, browser_click
    
    print(browser_open("https://github.com"))
    print(browser_extract("https://habr.com", "Список заголовков статей"))
"""
import os
import logging
from typing import Optional
from config import DATA_DIR

logger = logging.getLogger("BrowserAgent")

_PROFILE_DIR = os.path.join(DATA_DIR, "browser_profile")
os.makedirs(_PROFILE_DIR, exist_ok=True)

_browser_ctx = None  # persistent context


def _ensure_playwright():
    try:
        from playwright.sync_api import sync_playwright
        return sync_playwright
    except ImportError:
        return None


def _get_context():
    """Lazy init persistent browser context."""
    global _browser_ctx
    if _browser_ctx is not None:
        return _browser_ctx
    sp = _ensure_playwright()
    if not sp:
        return None
    try:
        pw = sp().start()
        _browser_ctx = pw.chromium.launch_persistent_context(
            user_data_dir=_PROFILE_DIR,
            headless=False,  # видимый — чтобы Влад мог сам логиниться
            viewport={"width": 1280, "height": 800},
            args=["--disable-blink-features=AutomationControlled"],
        )
        return _browser_ctx
    except Exception as e:
        logger.error(f"Playwright init failed: {e}")
        return None


def is_available() -> bool:
    return _ensure_playwright() is not None


# ============================================================
# Action API
# ============================================================
def browser_open(url: str) -> str:
    """Открыть URL в браузере и вернуть title."""
    ctx = _get_context()
    if not ctx:
        return "Playwright не установлен. `pip install playwright && playwright install chromium`"
    try:
        page = ctx.new_page() if not ctx.pages else ctx.pages[0]
        page.goto(url, timeout=30000)
        page.wait_for_load_state("domcontentloaded")
        title = page.title()
        return f"✅ Открыто: {url}\nЗаголовок: {title}"
    except Exception as e:
        return f"browser_open error: {e}"


def browser_extract(url: str, instruction: str = "Весь видимый текст") -> str:
    """
    Открывает URL и возвращает данные по инструкции.
    Простая версия — отдаёт чистый текст страницы, LLM сам решит что вытащить.
    """
    ctx = _get_context()
    if not ctx:
        return "Playwright не установлен."
    try:
        page = ctx.new_page() if not ctx.pages else ctx.pages[0]
        page.goto(url, timeout=30000)
        page.wait_for_load_state("networkidle", timeout=15000)
        text = page.evaluate("() => document.body.innerText")
        return f"📄 {url}\nИнструкция: {instruction}\n\nСодержимое:\n{text[:5000]}"
    except Exception as e:
        return f"browser_extract error: {e}"


def browser_click(selector: str) -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return "Сначала открой страницу"
    try:
        page = ctx.pages[0]
        page.click(selector, timeout=10000)
        return f"✅ Клик: {selector}"
    except Exception as e:
        return f"click error: {e}"


def browser_fill(selector: str, text: str) -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return "Сначала открой страницу"
    try:
        page = ctx.pages[0]
        page.fill(selector, text)
        return f"✅ Введено в {selector}"
    except Exception as e:
        return f"fill error: {e}"


def browser_screenshot(path: Optional[str] = None) -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return "Сначала открой страницу"
    try:
        page = ctx.pages[0]
        if not path:
            import time
            path = os.path.join(DATA_DIR, f"browser_screenshot_{int(time.time())}.png")
        page.screenshot(path=path, full_page=True)
        return f"📸 {path}"
    except Exception as e:
        return f"screenshot error: {e}"


def browser_close():
    global _browser_ctx
    if _browser_ctx is not None:
        try:
            _browser_ctx.close()
        except Exception:
            pass
        _browser_ctx = None


# ============================================================
# Live mode: a11y snapshot + ref-based clicks (для звонка Среды)
# ============================================================
# Каждая страница хранит свою таблицу рефов: ref -> {selector, role, name}
# Среда не работает с CSS-се# лекторами напрямую — она кликает по @e1, @e2 и т.д., потому что
# (а) числовые рефы стабильнее CSS, (б) их легче парсить из ответа LLM.

_REF_MAPS: dict[str, dict[str, dict]] = {}  # page_url -> {ref: {sel, role, name}}

_SNAPSHOT_JS = r"""
() => {
    const SELECTORS = 'a, button, input:not([type=hidden]), textarea, select, [role=button], [role=link], [role=textbox], [role=checkbox], [role=radio], [role=tab], [role=menuitem], [contenteditable=true]';
    const els = Array.from(document.querySelectorAll(SELECTORS));
    const isVisible = (el) => {
        const r = el.getBoundingClientRect();
        if (r.width < 1 || r.height < 1) return false;
        const cs = getComputedStyle(el);
        if (cs.visibility === 'hidden' || cs.display === 'none' || cs.opacity === '0') return false;
        return r.top < innerHeight + 100 && r.bottom > -100;
    };
    const cssPath = (el) => {
        if (el.id) return '#' + CSS.escape(el.id);
        const parts = [];
        let cur = el;
        while (cur && cur.nodeType === 1 && parts.length < 6) {
            let part = cur.tagName.toLowerCase();
            if (cur.classList.length) part += '.' + Array.from(cur.classList).slice(0,2).map(c => CSS.escape(c)).join('.');
            const sibs = cur.parentNode ? Array.from(cur.parentNode.children).filter(c => c.tagName === cur.tagName) : [];
            if (sibs.length > 1) part += `:nth-of-type(${sibs.indexOf(cur)+1})`;
            parts.unshift(part);
            cur = cur.parentNode;
        }
        return parts.join(' > ');
    };
    const result = [];
    let n = 0;
    for (const el of els) {
        if (!isVisible(el)) continue;
        n++;
        const tag = el.tagName.toLowerCase();
        const role = el.getAttribute('role') || ({
            'a':'link','button':'button','input':'input','textarea':'textbox','select':'select'
        }[tag] || tag);
        let name = (el.getAttribute('aria-label') || el.innerText || el.value || el.placeholder || el.title || '').trim();
        if (name.length > 80) name = name.slice(0, 80) + '…';
        result.push({ ref: '@e' + n, role, name, sel: cssPath(el) });
        if (n >= 80) break;
    }
    return { url: location.href, title: document.title, elements: result };
}
"""


def snapshot() -> dict:
    """
    Возвращает компактный снимок страницы для LLM:
        {
          "url": "...",
          "title": "...",
          "elements_text": "@e1 [button] Войти\n@e2 [input] Email\n...",
          "count": 17
        }
    Также обновляет глобальную ref-таблицу для click_ref/type_ref.
    """
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return {"error": "Сначала открой страницу"}
    try:
        page = ctx.pages[0]
        data = page.evaluate(_SNAPSHOT_JS)
        url = data.get("url", "")
        refmap = {}
        lines = []
        for e in data.get("elements", []):
            refmap[e["ref"]] = {"sel": e["sel"], "role": e["role"], "name": e["name"]}
            lines.append(f'{e["ref"]} [{e["role"]}] {e["name"]}'.rstrip())
        _REF_MAPS[url] = refmap
        return {
            "url": url,
            "title": data.get("title", ""),
            "elements_text": "\n".join(lines),
            "count": len(lines),
        }
    except Exception as e:
        return {"error": f"snapshot error: {e}"}


def _resolve_ref(ref: str) -> Optional[str]:
    """ref ('@e3') → CSS selector. Берёт из последнего snapshot."""
    ref = ref.strip()
    if not ref.startswith("@e"):
        return ref  # уже селектор
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return None
    url = ctx.pages[0].url
    refmap = _REF_MAPS.get(url) or {}
    entry = refmap.get(ref)
    return entry["sel"] if entry else None


def click_ref(ref: str) -> str:
    """Клик по @eN из последнего snapshot."""
    sel = _resolve_ref(ref)
    if not sel:
        return f"❌ ref {ref} не найден — сделай snapshot заново"
    return browser_click(sel)


def type_ref(ref: str, text: str, press_enter: bool = False) -> str:
    sel = _resolve_ref(ref)
    if not sel:
        return f"❌ ref {ref} не найден"
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return "Сначала открой страницу"
    try:
        page = ctx.pages[0]
        page.fill(sel, text)
        if press_enter:
            page.press(sel, "Enter")
        return f"✅ Введено в {ref}: {text[:60]}"
    except Exception as e:
        return f"type error: {e}"


def press_key(key: str) -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return "Сначала открой страницу"
    try:
        ctx.pages[0].keyboard.press(key)
        return f"✅ Нажата клавиша: {key}"
    except Exception as e:
        return f"press error: {e}"


def scroll(dy: int = 600) -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages:
        return "Сначала открой страницу"
    try:
        ctx.pages[0].evaluate(f"window.scrollBy(0, {int(dy)})")
        return f"↕ Проскроллено на {dy}"
    except Exception as e:
        return f"scroll error: {e}"


def go_back() -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages: return "Сначала открой страницу"
    try:
        ctx.pages[0].go_back()
        return "← назад"
    except Exception as e:
        return f"back error: {e}"


def go_forward() -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages: return "Сначала открой страницу"
    try:
        ctx.pages[0].go_forward()
        return "→ вперёд"
    except Exception as e:
        return f"forward error: {e}"


def current_url() -> str:
    ctx = _get_context()
    if not ctx or not ctx.pages: return ""
    try: return ctx.pages[0].url
    except Exception: return ""


def screenshot_b64(jpeg_quality: int = 60, max_width: int = 1280) -> Optional[str]:
    """Скриншот текущей страницы для live-UI/vision. Возвращает base64 JPEG."""
    import base64, io
    ctx = _get_context()
    if not ctx or not ctx.pages: return None
    try:
        page = ctx.pages[0]
        png = page.screenshot(type="jpeg", quality=jpeg_quality, full_page=False)
        return base64.b64encode(png).decode()
    except Exception as e:
        logger.warning(f"screenshot_b64 fail: {e}")
        return None
