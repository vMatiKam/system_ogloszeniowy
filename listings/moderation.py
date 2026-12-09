import os
import re
import requests

FORBIDDEN_WORDS = ['scam', 'oszust', 'spam', 'kurwa', 'chuj', 'jebac', 'debil']


def _local_fallback_moderation(text):
    text_lower = (text or "").lower()
    for word in FORBIDDEN_WORDS:
        if word in text_lower:
            return False, 90, f"Wykryto niedozwolone słowo: '{word}'"

    card_pattern = r'\b(?:\d[ -]*?){13,16}\b'
    if re.search(card_pattern, text_lower):
        return False, 95, "Wykryto potencjalny numer karty płatniczej (ryzyko oszustwa)."

    return True, 5, "Zweryfikowano lokalnie."


def analyze_content_with_ai(text="", image_url="", context="general"):
    """
    Wysyła tekst i/lub URL zdjęcia z Cloudinary do mikroserwisu AI w Go.
    Zwraca krotkę: (is_approved: bool, risk_score: int, reason: str)
    """
    ai_service_url = os.getenv("AI_SERVICE_URL", "").rstrip("/")
    if not ai_service_url:
        return _local_fallback_moderation(text)

    try:
        resp = requests.post(
            f"{ai_service_url}/api/v1/moderate",
            json={"text": text or "", "image_url": image_url or "", "context": context},
            timeout=10
        )
        if resp.status_code == 200:
            data = resp.json() or {}
            return (
                bool(data.get("is_approved", True)),
                int(data.get("risk_score", 0)),
                str(data.get("reason", ""))
            )
    except requests.RequestException:
        pass

    return _local_fallback_moderation(text)


def analyze_text_content(text):
    """Zachowanie kompatybilności wstecznej dla istniejących wywołań w views.py."""
    is_approved, _, reason = analyze_content_with_ai(text=text)
    return is_approved, (None if is_approved else reason)


def semantic_search_with_ai(query, listings_qs):
    """
    Odpytuje mikroserwis w Go o semantyczne dopasowanie ogłoszeń.
    Zwraca posortowaną listę ID ogłoszeń lub None (gdy mikroserwis niedostępny).
    """
    ai_service_url = os.getenv("AI_SERVICE_URL", "").rstrip("/")
    if not ai_service_url or not query:
        return None

    payload_items = [
        {
            "id": item.id,
            "title": item.title,
            "description": item.description[:200],
            "category": item.category.name if item.category else "",
        }
        for item in listings_qs[:120]
    ]

    try:
        resp = requests.post(
            f"{ai_service_url}/api/v1/search",
            json={"query": query, "listings": payload_items},
            timeout=12
        )
        if resp.status_code == 200:
            data = resp.json() or {}
            results = data.get("results") or []
            return [r["id"] for r in results]
    except requests.RequestException:
        pass

    return None