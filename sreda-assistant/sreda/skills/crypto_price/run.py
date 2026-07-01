"""Skill: crypto_price — пример пользовательского расширения."""
import httpx


def run(args: dict) -> str:
    coin = args.get("coin", "bitcoin").lower()
    vs = args.get("vs", "usd").lower()
    try:
        r = httpx.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": coin, "vs_currencies": vs,
                    "include_24hr_change": "true"},
            timeout=10,
        )
        data = r.json()
        if coin not in data:
            return f"Не нашёл монету '{coin}'. Попробуй bitcoin / ethereum / solana"
        price = data[coin][vs]
        change = data[coin].get(f"{vs}_24h_change", 0)
        arrow = "▲" if change >= 0 else "▼"
        return f"{coin.upper()} = {price:,} {vs.upper()} ({arrow} {change:+.2f}% за 24ч)"
    except Exception as e:
        return f"Ошибка запроса CoinGecko: {e}"
