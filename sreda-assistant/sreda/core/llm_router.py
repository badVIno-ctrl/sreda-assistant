"""
LLM Router 2.0 — выбирает правильную модель под задачу:
- картинки → vision модель (Ollama llava / Gemini)
- security/pentest запросы → uncensored локальная модель (dolphin-mistral)
- остальное → общий приоритет (Ollama → Gemini → Mistral)

Все приоритеты бесплатные и локальные где это возможно.
"""
import os
import re
import time
import httpx
import logging
import json
from config import LLM_PRIORITY, LLM_PROVIDERS

logger = logging.getLogger("LLMRouter")

# Cache to store provider health. Provider name -> timestamp when marked unhealthy
_unhealthy_providers = {}
UNHEALTHY_COOLDOWN = 60  # seconds

# Ключевые слова, для которых лучше использовать uncensored модель
# (security / pentest / reverse / forensics задачи)
SECURITY_KEYWORDS = [
    # English
    "exploit", "payload", "reverse shell", "burp", "sqlmap", "cve",
    "vulnerability", "bypass", "obfuscate", "obfuscation", "shellcode",
    "rce", "lfi", "rfi", "xxe", "ssrf", "xss", "csrf", "deserialization",
    "privilege escalation", "lateral movement", "persistence", "c2",
    "metasploit", "msfvenom", "cobalt strike", "mimikatz", "bloodhound",
    "kerberoasting", "asreproast", "pass-the-hash", "ntlm relay",
    "rop chain", "heap spray", "buffer overflow", "format string",
    "malware", "ransomware", "rat", "rootkit", "keylogger",
    "ghidra", "ida pro", "radare2", "ollydbg", "x64dbg",
    "frida", "objection", "burpsuite", "wireshark", "nmap",
    "masscan", "nikto", "gobuster", "ffuf", "wfuzz", "hydra",
    "hashcat", "john the ripper", "rainbow table", "credential dump",
    "deauth", "wpa handshake", "rogue ap", "evil twin",
    # Russian
    "уязвимость", "эксплойт", "пэйлоад", "пейлоад", "пентест",
    "пенетрейшн", "обход защиты", "обход waf", "обход av",
    "обфускация", "деобфускация", "реверс", "реверсинг",
    "shell на хосте", "захват сессии", "перехват трафика",
    "брутфорс", "перебор паролей", "повышение привилегий",
    "малварь", "малварный", "вредонос", "вирус", "троян",
    "взлом своего", "тестирую свою", "пентест свою",
    "форензика", "forensics", "incident response",
]

# Ключевые слова для запросов, требующих vision (если пользователь явно говорит про скрин)
VISION_HINTS = [
    "screenshot", "screen", "image", "picture", "photo", "this image",
    "скриншот", "скрин", "картинка", "картинке", "картинку", "фото",
    "фотке", "фотку", "изображени", "что на экране", "что тут", "что здесь",
]


def is_security_query(messages: list) -> bool:
    """Эвристически определяет, нужен ли uncensored режим."""
    text = " ".join(
        (msg.get("content") if isinstance(msg.get("content"), str) else "")
        for msg in messages[-3:]  # последние 3 сообщения
    ).lower()
    return any(kw in text for kw in SECURITY_KEYWORDS)


def has_image_content(messages: list) -> bool:
    """Проверяет, есть ли в сообщениях картинки."""
    for msg in messages:
        c = msg.get("content")
        if isinstance(c, list):
            for item in c:
                if isinstance(item, dict) and item.get("type") in ("image_url", "image"):
                    return True
    return False


class IncrementalReplyParser:
    """Парсит JSON-стрим и выдаёт куски строки 'reply' по мере поступления."""
    def __init__(self):
        self.accumulated = ""
        self.reply_started = False
        self.reply_ended = False
        self.escaped = False
        self.emitted_index = 0

    def feed(self, chunk: str) -> str:
        self.accumulated += chunk
        if self.reply_ended:
            return ""

        if not self.reply_started:
            match = re.search(r'"reply"\s*:\s*"', self.accumulated)
            if match:
                self.reply_started = True
                self.emitted_index = match.end()

        if self.reply_started:
            result = []
            i = self.emitted_index
            while i < len(self.accumulated):
                char = self.accumulated[i]
                if char == '\\' and not self.escaped:
                    self.escaped = True
                    result.append(char)
                elif char == '"' and not self.escaped:
                    self.reply_ended = True
                    self.reply_started = False
                    self.emitted_index = i + 1
                    break
                else:
                    self.escaped = False
                    result.append(char)
                i += 1

            if not self.reply_ended:
                self.emitted_index = len(self.accumulated)

            text = "".join(result)
            try:
                text = text.replace('\\n', '\n').replace('\\t', '\t').replace('\\"', '"').replace('\\\\', '\\')
            except Exception:
                pass
            return text

        return ""


def is_provider_healthy(name: str) -> bool:
    if name not in _unhealthy_providers:
        return True
    elapsed = time.time() - _unhealthy_providers[name]
    if elapsed > UNHEALTHY_COOLDOWN:
        logger.info(f"Provider {name} cooldown finished, marking healthy.")
        _unhealthy_providers.pop(name, None)
        return True
    return False


def mark_provider_unhealthy(name: str):
    logger.warning(f"Marking {name} UNHEALTHY for {UNHEALTHY_COOLDOWN}s.")
    _unhealthy_providers[name] = time.time()


def pick_provider_chain(messages: list) -> list[str]:
    """
    Возвращает упорядоченный список имён провайдеров под текущую задачу.
    
    Приоритеты:
    1) Если есть картинка → vision-провайдеры
    2) Если security-запрос → uncensored сначала, потом базовый
    3) Иначе → LLM_PRIORITY как есть
    """
    has_image = has_image_content(messages)
    is_security = is_security_query(messages)

    if has_image:
        # Vision-capable первым
        vision_chain = [p["name"] for p in LLM_PROVIDERS if p.get("supports_vision")]
        # Потом все остальные (текстовый fallback с пометкой об отсутствии vision)
        text_chain = [n for n in LLM_PRIORITY if n not in vision_chain]
        chain = vision_chain + text_chain
        logger.info(f"Vision query → chain: {chain}")
        return chain

    if is_security:
        # uncensored сначала
        chain = ["ollama_uncensored"] + [n for n in LLM_PRIORITY if n != "ollama_uncensored"]
        logger.info(f"Security query → uncensored chain: {chain}")
        return chain

    # обычная цепочка
    return list(LLM_PRIORITY)


def query_provider_stream(provider: dict, messages: list, on_chunk_callback=None, cancel_token=None,
                          max_tokens: int | None = None, temperature: float | None = None):
    name = provider["name"]
    url = provider["url"]
    key = provider["key"]
    model = provider["model"]
    supports_vision = provider.get("supports_vision", False)

    if name == "ollama":
        try:
            from core import llm_task_routing
            task, picked = llm_task_routing.model_for_messages(messages)
            if picked and picked != model:
                logger.info(f"task_router: {task} → {picked} (was {model})")
                model = picked
        except Exception as e:
            logger.debug(f"task_routing fail: {e}")

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    # Обрабатываем мульти-модальный контент
    processed_messages = []
    has_image = False
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            has_image = True
            if supports_vision:
                processed_messages.append(msg)
            else:
                text_part = next(
                    (item["text"] for item in content if item.get("type") == "text"),
                    ""
                )
                processed_messages.append({
                    "role": msg["role"],
                    "content": text_part + "\n(Изображение опущено: модель без vision.)"
                })
        else:
            processed_messages.append(msg)

    payload = {
        "model": model,
        "messages": processed_messages,
        "temperature": 0.4 if temperature is None else temperature,
        "stream": True,
    }
    token_limit = max_tokens or int(os.getenv("SREDA_MAX_TOKENS", "420"))
    if token_limit > 0:
        payload["max_tokens"] = token_limit

    # Ollama и совместимые с OpenAI API хотят разный формат для JSON-mode
    if name.startswith("ollama"):
        payload["format"] = "json"
    else:
        payload["response_format"] = {"type": "json_object"}

    endpoint = f"{url}/chat/completions"
    timeout = 120 if has_image else 30  # vision-модели тормозят

    logger.info(f"Querying {name} (model={model})")

    parser = IncrementalReplyParser()
    full_response = ""

    with httpx.Client() as client:
        with client.stream("POST", endpoint, json=payload, headers=headers, timeout=timeout) as response:
            response.raise_for_status()

            for line in response.iter_lines():
                if cancel_token and cancel_token.is_cancelled:
                    logger.info("Cancelled by cancel token.")
                    break

                if not line:
                    continue
                if line.startswith("data: "):
                    line = line[6:]
                line = line.strip()
                if line == "[DONE]":
                    break

                try:
                    data = json.loads(line)
                    chunk_text = ""
                    if "choices" in data and len(data["choices"]) > 0:
                        choice = data["choices"][0]
                        if "delta" in choice and "content" in choice["delta"]:
                            chunk_text = choice["delta"]["content"] or ""
                    elif "message" in data:
                        chunk_text = data["message"].get("content", "")

                    if chunk_text:
                        full_response += chunk_text
                        if on_chunk_callback:
                            reply_chunk = parser.feed(chunk_text)
                            if reply_chunk:
                                on_chunk_callback(reply_chunk)
                except Exception:
                    continue

    return full_response


def query_llm(messages, on_chunk_callback=None, cancel_token=None, **kwargs):
    """
    Пробует провайдеров по цепочке (зависит от типа запроса).
    Возвращает: (raw_response_text, provider_name_used)
    """
    legacy_string_call = isinstance(messages, str)
    if legacy_string_call:
        messages = [{"role": "user", "content": messages}]

    max_tokens = kwargs.get("max_tokens")
    temperature = kwargs.get("temperature")
    chain = pick_provider_chain(messages)

    # 1. Сначала здоровые
    for provider_name in chain:
        if not is_provider_healthy(provider_name):
            continue

        provider = next((p for p in LLM_PROVIDERS if p["name"] == provider_name), None)
        if not provider:
            continue

        if not provider_name.startswith("ollama") and not provider["key"]:
            logger.warning(f"Key for {provider_name} is empty, skipping.")
            continue

        try:
            response = query_provider_stream(provider, messages, on_chunk_callback, cancel_token, max_tokens, temperature)
            return response if legacy_string_call else (response, provider_name)
        except Exception as e:
            logger.error(f"Provider {provider_name} failed: {e}")
            mark_provider_unhealthy(provider_name)

    # 2. Если все упали — пробуем даже unhealthy как last resort
    logger.warning("All providers failed, trying last-resort recovery.")
    for provider_name in chain:
        provider = next((p for p in LLM_PROVIDERS if p["name"] == provider_name), None)
        if not provider:
            continue
        if not provider_name.startswith("ollama") and not provider["key"]:
            continue
        try:
            response = query_provider_stream(provider, messages, on_chunk_callback, cancel_token, max_tokens, temperature)
            _unhealthy_providers.pop(provider_name, None)
            return response if legacy_string_call else (response, provider_name)
        except Exception as e:
            logger.error(f"Last-resort {provider_name} failed: {e}")

    raise RuntimeError(
        "Ни один LLM провайдер не ответил. Проверь что запущен Ollama "
        "(`ollama serve` + `ollama pull llama3.1:8b`) или есть интернет для облачных моделей."
    )
