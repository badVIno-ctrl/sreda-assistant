import concurrent.futures
import re
import httpx
import logging
from duckduckgo_search import DDGS

logger = logging.getLogger("DeepSearch")

def fetch_page_content(url: str) -> str:
    """Fetch URL content and return clean plain text (first 1500 chars)."""
    if not url:
        return ""
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        # Follow redirects, use reasonable 5s timeout
        r = httpx.get(url, timeout=5, headers=headers, follow_redirects=True)
        text = r.text
        # Remove script and style elements
        text = re.sub(r"<script.*?</script>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<style.*?</style>", " ", text, flags=re.S | re.I)
        # Remove HTML tags
        text = re.sub(r"<[^>]+>", " ", text)
        # Collapse whitespace
        text = re.sub(r"\s+", " ", text).strip()
        return text[:1500]
    except Exception as e:
        logger.warning(f"Failed to fetch content from {url}: {e}")
        return ""

def deep_search(query: str) -> str:
    """
    Executes search, fetches top 3 page contents in parallel, and merges into a comprehensive context.
    """
    logger.info(f"Starting deep web search for: '{query}'")
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=10))
            
        if not results:
            return f"Поиск по запросу '{query}' не дал результатов."
            
        results_list = []
        urls_to_fetch = []
        
        for idx, r in enumerate(results, 1):
            title = r.get("title", "Без заголовка")
            body = r.get("body", "")
            href = r.get("href", "")
            results_list.append(f"{idx}. **{title}**\n{body}\nСсылка: {href}\n")
            if idx <= 3 and href:
                urls_to_fetch.append(href)
                
        # Fetch page contents in parallel
        fetched_contents = {}
        if urls_to_fetch:
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
                future_to_url = {executor.submit(fetch_page_content, url): url for url in urls_to_fetch}
                for future in concurrent.futures.as_completed(future_to_url):
                    url = future_to_url[future]
                    try:
                        content = future.result()
                        if content:
                            fetched_contents[url] = content
                    except Exception as exc:
                        logger.warning(f"Url {url} generated exception: {exc}")
                    
        # Merge search snippets and page content
        output = [f"Результаты поиска по запросу '{query}':\n"]
        for idx, r in enumerate(results, 1):
            title = r.get("title", "Без заголовка")
            body = r.get("body", "")
            href = r.get("href", "")
            output.append(f"{idx}. **{title}**\nSnippet: {body}")
            if href in fetched_contents:
                output.append(f"Полное содержимое страницы:\n{fetched_contents[href]}")
            output.append(f"Ссылка: {href}\n---")
            
        return "\n".join(output)
    except Exception as e:
        logger.error(f"Deep search error: {e}")
        return f"Не удалось выполнить глубокий поиск. Ошибка: {str(e)}"
