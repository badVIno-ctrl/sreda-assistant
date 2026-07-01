import os
try:
    from dotenv import load_dotenv
except Exception:
    def load_dotenv(*args, **kwargs):
        return None

load_dotenv()

# GitHub-токен (деплой/облако/эволюция) берётся только из окружения/.env.
# Задай свой GITHUB_TOKEN в .env, если нужен автодеплой.

# ============================================================
# API Keys and URLs (бесплатные / локальные)
# ============================================================
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
MISTRAL_API_KEY = os.getenv("MISTRAL_API_KEY", "").strip()
MISTRAL_API_URL = "https://api.mistral.ai/v1"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/v1")

# Groq — бесплатный быстрый облачный мозг (OpenAI-совместимый). Improvement Pack v1.
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_API_URL = os.getenv("GROQ_API_URL", "https://api.groq.com/openai/v1").strip()
GROQ_MODEL = os.getenv("SREDA_GROQ_MODEL", "llama-3.3-70b-versatile").strip()
# Пул Groq-ключей (Improvement Pack v2). Несколько ключей через запятую →
# core/key_pool.py крутит их round-robin с cooldown по 429. Если пусто —
# используется одиночный GROQ_API_KEY, либо встроенный fallback-список.
GROQ_API_KEYS = os.getenv("GROQ_API_KEYS", "").strip()
REMOTE_MODEL_URL = os.getenv("SREDA_REMOTE_MODEL_URL", "").strip()
REMOTE_MODEL_KEY = os.getenv("SREDA_REMOTE_MODEL_KEY", "").strip()
REMOTE_MODEL_NAME = os.getenv("SREDA_REMOTE_MODEL_NAME", "qwen2.5:14b").strip()
REMOTE_MODEL_SUPPORTS_VISION = os.getenv("SREDA_REMOTE_MODEL_VISION", "0") == "1"

# ============================================================
# Локальные модели Ollama (бесплатно, оффлайн)
# Установи через `ollama pull <name>`.
# ============================================================
# Базовая модель (быстрая, для большинства задач):
MODEL_LOCAL = os.getenv("SREDA_MODEL_LOCAL", "llama3.1:8b")
# Без цензуры (для white-hat / security задач):
MODEL_LOCAL_UNCENSORED = os.getenv("SREDA_MODEL_UNCENSORED", "dolphin-mistral:7b")
# Vision (понимает картинки и скриншоты):
MODEL_LOCAL_VISION = os.getenv("SREDA_MODEL_VISION", "llava:7b")
# Эмбеддинги для памяти/RAG:
MODEL_LOCAL_EMBED = os.getenv("SREDA_MODEL_EMBED", "nomic-embed-text")

# Для совместимости со старым кодом:
MODEL_API = "mistral-small-latest"

# ============================================================
# Приоритет LLM провайдеров
# Сначала пытаемся локально (Ollama → бесплатно, оффлайн, приватно),
# облако — только как fallback.
# ============================================================
# SREDA_BRAIN_MODE=cloud (по умолчанию) → Groq → удалённый Ollama → локальный → Gemini → Mistral
# SREDA_BRAIN_MODE=local  → локальный Ollama первым (приватность), облако как fallback
BRAIN_MODE = os.getenv("SREDA_BRAIN_MODE", "cloud").strip().lower()

_cloud_first = ["groq"]
if REMOTE_MODEL_URL:
    _cloud_first.append("ollama_remote")
_cloud_first += ["gemini", "ollama", "mistral"]

_local_first = ["ollama"]
if REMOTE_MODEL_URL:
    _local_first.append("ollama_remote")
_local_first += ["groq", "gemini", "mistral"]

LLM_PRIORITY = _local_first if BRAIN_MODE == "local" else _cloud_first

LLM_PROVIDERS = [
    {
        "name": "ollama",
        "key": "",
        "url": OLLAMA_URL,
        "model": MODEL_LOCAL,
        "supports_vision": False,
    },
    {
        "name": "ollama_vision",
        "key": "",
        "url": OLLAMA_URL,
        "model": MODEL_LOCAL_VISION,
        "supports_vision": True,
    },
    {
        "name": "ollama_uncensored",
        "key": "",
        "url": OLLAMA_URL,
        "model": MODEL_LOCAL_UNCENSORED,
        "supports_vision": False,
    },
]

if REMOTE_MODEL_URL:
    LLM_PROVIDERS.append(
        {
            "name": "ollama_remote",
            "key": REMOTE_MODEL_KEY,
            "url": REMOTE_MODEL_URL,
            "model": REMOTE_MODEL_NAME,
            "supports_vision": REMOTE_MODEL_SUPPORTS_VISION,
        }
    )

LLM_PROVIDERS += [
    {
        "name": "groq",
        "key": GROQ_API_KEY,
        "url": GROQ_API_URL,
        "model": GROQ_MODEL,
        "supports_vision": False,
    },
    {
        "name": "gemini",
        "key": GEMINI_API_KEY,
        "url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "supports_vision": True,
    },
    {
        "name": "mistral",
        "key": MISTRAL_API_KEY,
        "url": MISTRAL_API_URL,
        "model": MODEL_API,
        "supports_vision": False,
    },
]


# Groq fast fallback (8b-instant) — лимиты в разы выше, чем у 70b.
# Если 70b упрётся в TPM/RPD, роутер переключится сюда автоматически.
GROQ_FAST_MODEL = os.getenv("SREDA_GROQ_FAST_MODEL", "llama-3.1-8b-instant").strip()
if GROQ_API_KEY:
    LLM_PROVIDERS.append({
        "name": "groq_fast", "key": GROQ_API_KEY, "url": GROQ_API_URL,
        "model": GROQ_FAST_MODEL, "supports_vision": False,
    })
    if "groq" in LLM_PRIORITY:
        LLM_PRIORITY.insert(LLM_PRIORITY.index("groq") + 1, "groq_fast")
    else:
        LLM_PRIORITY.insert(0, "groq_fast")

# ============================================================
# Server configuration
# ============================================================
SERVER_HOST = "0.0.0.0"
SERVER_PORT = 5000

# ============================================================
# User configuration
# ============================================================
USER_NAME = os.getenv("SREDA_USER_NAME", "друг")
ASSISTANT_NAME = os.getenv("SREDA_ASSISTANT_NAME", "Среда")

# Профиль пользователя (опционально) — задаётся через окружение, по умолчанию пусто.
# Заполни SREDA_USER_IDENTITY в .env, если хочешь, чтобы Среда знала контекст о тебе.
USER_IDENTITY = os.getenv("SREDA_USER_IDENTITY", "")

# Whitelist целей (опционально) — если хочешь чтобы Среда помогала
# только по своим серверам/доменам. Оставь пустым = разрешено всё.
SECURITY_TARGETS_WHITELIST: list[str] = [
    # "192.168.0.0/16",
    # "my-server.com",
]

# ============================================================
# File paths
# ============================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "sreda.db")
VECTOR_DB_PATH = os.path.join(DATA_DIR, "vector_memory")
LOGS_DIR = os.path.join(DATA_DIR, "logs")

# ============================================================
# Феатуры (включай по мере установки зависимостей)
# ============================================================
FEATURE_VECTOR_MEMORY = os.getenv("SREDA_VECTOR_MEMORY", "auto")  # auto|on|off
FEATURE_REFLECTION = os.getenv("SREDA_REFLECTION", "auto")
FEATURE_BROWSER = os.getenv("SREDA_BROWSER", "auto")
FEATURE_TELEGRAM = os.getenv("SREDA_TELEGRAM", "auto")
FEATURE_TERMUX = os.getenv("SREDA_TERMUX", "auto")
FEATURE_LIVE_VOICE = os.getenv("SREDA_LIVE_VOICE", "auto")

# Telegram (Telethon) — заполни если хочешь чтобы Среда могла читать/писать твои чаты
# Получить тут: https://my.telegram.org/apps
TELEGRAM_API_ID = int(os.getenv("TELEGRAM_API_ID", "0"))
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH", "")
TELEGRAM_SESSION_NAME = os.getenv("TELEGRAM_SESSION_NAME", "sreda")

# Termux (телефон) — IP телефона в локалке + порт SSH-демона Termux
TERMUX_HOST = os.getenv("TERMUX_HOST", "")
TERMUX_PORT = int(os.getenv("TERMUX_PORT", "8022"))
TERMUX_USER = os.getenv("TERMUX_USER", "u0_a000")
TERMUX_KEY_PATH = os.getenv("TERMUX_KEY_PATH", os.path.expanduser("~/.ssh/id_ed25519"))

# Ensure directories exist
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(VECTOR_DB_PATH, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)

# ============================================================
# Giant-tier features
# ============================================================
# Корень проекта (для coding_agent и skills)
SREDA_ROOT = os.path.dirname(os.path.abspath(__file__))

# Папки для doc_index (Среда индексирует ВСЕ файлы рекурсивно)
DOC_INDEX_PATHS = [
    p.strip() for p in os.getenv(
        "SREDA_DOC_PATHS",
        os.path.join(os.path.expanduser("~"), "Documents")
    ).split(";") if p.strip()
]

# Wake word
PORCUPINE_ACCESS_KEY = os.getenv("PORCUPINE_ACCESS_KEY", "")
WAKE_WORDS = [w.strip() for w in os.getenv("SREDA_WAKE_WORDS", "jarvis,porcupine").split(",")]

# Proactive daemon
PROACTIVE_INTERVAL_MIN = int(os.getenv("SREDA_PROACTIVE_MIN", "30"))
PROACTIVE_ENABLED = os.getenv("SREDA_PROACTIVE", "1") == "1"

# ============================================================
# Telegram Control (управление Средой из «Избранного»)
# ============================================================
TG_CONTROL_ENABLED = os.getenv("TG_CONTROL_ENABLED", "1") == "1"
TG_CONTROL_CHAT = os.getenv("TG_CONTROL_CHAT", "me")  # me = Saved Messages

# Wake-regex: если пустой — используется встроенная умная логика
# (vocative «Среда, » + явное «эй Среда», без триггера на «в среду»).
# Можно переопределить через env (например, r"(?iu)\bсред[аеуы]\b").
TG_WAKE_REGEX = os.getenv("TG_WAKE_REGEX", "")
TG_CONTEXT_LIMIT = int(os.getenv("TG_CONTEXT_LIMIT", "8"))
TG_MAX_REPLY_LEN = int(os.getenv("TG_MAX_REPLY_LEN", "3800"))

# ============================================================
# Каналы для обучения стилю (только чтение — Среда подпишется)
# Категория важна: post_writer выбирает примеры из совпавшей.
# ============================================================
# По умолчанию пусто. Добавь свои каналы: [{"url": "https://t.me/...", "category": "..."}]
TG_LEARN_CHANNELS: list[dict] = []

# ============================================================
# Morning Brief (07:00 МСК + ежечасное обновление)
# ============================================================
TG_MORNING_ENABLED = os.getenv("TG_MORNING_ENABLED", "1") == "1"
TG_MORNING_TIME = os.getenv("TG_MORNING_TIME", "07:00")
TG_MORNING_TZ = os.getenv("TG_MORNING_TZ", "Europe/Moscow")
TG_MORNING_CITY = os.getenv("TG_MORNING_CITY", "Moscow")
TG_MORNING_UPDATE_START = int(os.getenv("TG_MORNING_UPDATE_START", "8"))
TG_MORNING_UPDATE_END = int(os.getenv("TG_MORNING_UPDATE_END", "23"))

# ============================================================
# Project Builder — Среда строит проекты с нуля
# ============================================================
# Единственная папка где Среда имеет право создавать/менять проекты.
# Любое действие project_builder'а вне этой папки — отказ.
SREDA_PROJECTS_DIR = os.getenv(
    "SREDA_PROJECTS_DIR",
    os.path.join(os.path.expanduser("~"), "sreda-projects"),
)
os.makedirs(SREDA_PROJECTS_DIR, exist_ok=True)

# Whitelist команд, которые Среда может запускать через sandbox-executor.
# Любая команда не из этого списка — отказ.
SREDA_PROJECT_CMD_WHITELIST = [
    # node-стек
    "npm", "npx", "node", "yarn", "pnpm", "bun", "bunx",
    # python-стек
    "python", "python3", "pip", "pip3", "uv", "poetry",
    # утилиты
    "git", "echo", "cat", "ls", "dir", "type", "mkdir", "touch",
    # билд/раннеры
    "vite", "tsx", "ts-node",
]

# Максимум попыток self-heal loop'а (запустил → упало → починил → ретрай).
SREDA_PROJECT_MAX_HEAL_ITERATIONS = int(os.getenv("SREDA_PROJECT_MAX_HEAL", "5"))

# Таймаут одной команды по умолчанию (сек). install/build могут идти долго.
SREDA_PROJECT_CMD_TIMEOUT = int(os.getenv("SREDA_PROJECT_CMD_TIMEOUT", "300"))

# ============================================================
# Wake Listener — Среда «всегда вкл», слушает ключевое слово
# ============================================================
WAKE_LISTENER_AUTOSTART = os.getenv("WAKE_LISTENER_AUTOSTART", "1") == "1"
WAKE_LISTEN_TIMEOUT_SEC = int(os.getenv("WAKE_LISTEN_TIMEOUT_SEC", "12"))
WAKE_SILENCE_TAIL_SEC = float(os.getenv("WAKE_SILENCE_TAIL_SEC", "0.9"))
