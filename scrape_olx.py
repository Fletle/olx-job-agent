import argparse
import ast
import json
import re
from pathlib import Path
from urllib.parse import quote_plus, urljoin

import requests

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
REVIEWS_DIR = ROOT / "reviews"
OLX_BASE = "https://www.olx.pl"


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def extract_state(html: str) -> dict:
    match = re.search(r'window\.__PRERENDERED_STATE__\s*=\s*"(.*?)";', html, re.S)
    if not match:
        raise ValueError("Could not find OLX prerendered state")
    state_text = ast.literal_eval('"' + match.group(1) + '"')
    return json.loads(state_text)


def compact_offer(raw: dict) -> dict:
    title = raw.get("title") or raw.get("name") or "Untitled offer"
    url = raw.get("url") or raw.get("href") or ""
    if url.startswith("/"):
        url = urljoin(OLX_BASE, url)

    params = raw.get("params") or []
    salary = None
    contract = None
    for param in params:
        key = str(param.get("key") or param.get("name") or "").lower()
        value = param.get("value") or param.get("normalizedValue") or param.get("label")
        if isinstance(value, dict):
            value = value.get("label") or value.get("value")
        if not value:
            continue
        if "salary" in key or "wynagrodzenie" in key or "price" in key:
            salary = str(value)
        if "contract" in key or "umowa" in key:
            contract = str(value)

    location = raw.get("location") or {}
    if isinstance(location, dict):
        city = location.get("cityName") or location.get("city") or location.get("name") or ""
        district = location.get("districtName") or ""
        location_text = ", ".join(part for part in [city, district] if part)
    else:
        location_text = str(location)

    return {
        "title": title,
        "url": url,
        "location": location_text,
        "salary": salary,
        "contract": contract,
        "description": raw.get("description") or "",
        "created_time": raw.get("createdTime") or raw.get("lastRefreshTime") or "",
    }


def collect_offers(state: dict) -> list[dict]:
    listing = state.get("listing", {}).get("listing", {})
    raw_ads = listing.get("ads") or listing.get("items") or []
    offers = []
    for item in raw_ads:
        if isinstance(item, dict):
            offers.append(compact_offer(item))
    return [offer for offer in offers if offer.get("url")]


def search_keyword(keyword: str, location_slug: str = "warszawa") -> list[dict]:
    url = f"{OLX_BASE}/praca/{location_slug}/q-{quote_plus(keyword)}/"
    response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    response.raise_for_status()
    state = extract_state(response.text)
    offers = collect_offers(state)
    for offer in offers:
        offer["query"] = keyword
        offer["search_url"] = url
    return offers


def score_offer(offer: dict, keywords: list[str]) -> int:
    haystack = " ".join(str(offer.get(key, "")) for key in ["title", "description", "location"]).lower()
    return sum(1 for keyword in keywords if keyword.lower() in haystack)


def run(profile_name: str) -> Path:
    config = load_config()
    profile = config["profiles"][profile_name]
    keywords = profile["keywords"]
    seen = set()
    rows = []

    for keyword in keywords[:8]:
        try:
            offers = search_keyword(keyword)
        except Exception as exc:
            print(f"WARN {keyword}: {exc}")
            continue
        for offer in offers:
            key = offer["url"]
            if key in seen:
                continue
            seen.add(key)
            offer["score"] = score_offer(offer, keywords)
            rows.append(offer)

    rows.sort(key=lambda item: item.get("score", 0), reverse=True)
    max_offers = config["search"].get("max_offers", 25)
    output = ROOT / f"olx-{profile_name}-offers.json"
    output.write_text(json.dumps(rows[:max_offers], ensure_ascii=False, indent=2), encoding="utf-8")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape OLX.pl job offers for review-first applications.")
    parser.add_argument("--profile", default="content")
    args = parser.parse_args()
    output = run(args.profile)
    print(output)
    offers = json.loads(output.read_text(encoding="utf-8"))
    for offer in offers[:10]:
        print(f"[{offer['score']}] {offer['title']} | {offer['location']} | {offer.get('salary') or ''}")
        print(offer["url"])


if __name__ == "__main__":
    main()
