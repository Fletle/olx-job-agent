import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REVIEWS_DIR = ROOT / "reviews"
OFFERS_PATH = ROOT / "olx-content-offers.json"
CONFIG_PATH = ROOT / "config.json"


def load_text(path: str, limit: int = 3200) -> str:
    text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    return text[:limit]


def draft_messages(offer: dict) -> tuple[str, str]:
    title = offer["title"]
    pl = f"""Dzień dobry,

chciałbym zgłosić swoją kandydaturę na stanowisko: {title}.

Jestem studentem i równolegle rozwijam się w tworzeniu treści, montażu wideo oraz pracy z nowoczesnymi narzędziami AI. Swobodnie komunikuję się po angielsku.

Chętnie porozmawiam o tym, jak mogę wesprzeć Państwa zespół w tworzeniu treści, social mediach i działaniach marketingowych.

Pozdrawiam,
Your Name"""

    en = f"""Hello,

I would like to apply for the position: {title}.

I am a university student developing practical skills in content creation, video editing, and modern AI workflows.

I would be happy to discuss how I can support your team with content creation, social media, and marketing activities.

Best regards,
Your Name"""
    return pl, en


def main() -> None:
    REVIEWS_DIR.mkdir(exist_ok=True)
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    offers = json.loads(OFFERS_PATH.read_text(encoding="utf-8"))[:6]
    profile = config["profiles"]["content"]
    cv_preview = load_text(profile["cv_markdown"])
    certificates = config["candidate"]["certificates"]

    index_lines = ["# OLX Content Profile Review Packets", ""]
    for idx, offer in enumerate(offers, 1):
        pl, en = draft_messages(offer)
        filename = f"content-{idx:02d}.md"
        path = REVIEWS_DIR / filename
        risks = []
        title_low = offer["title"].lower()
        if "google ads" in title_low or "meta ads" in title_low:
            risks.append("May require paid ads experience; confirm whether junior/learning path is acceptable.")
        if "b2b" in title_low:
            risks.append("B2B cooperation may require business setup or flexible contract terms.")
        if not risks:
            risks.append("Check exact duties, schedule, and contract type before applying.")

        md = f"""# {offer['title']}

- URL: {offer['url']}
- Location: {offer.get('location') or 'not listed'}
- Salary visibility: {offer.get('salary') or 'not listed'}
- Scraper score: {offer.get('score')}

## Why It Matches

This offer matches the configured content profile keywords and candidate skills.

## Risks / Questions

{chr(10).join(f'- {risk}' for risk in risks)}

## Recommended Attachments

- CV: {profile['cv']}
- English C1 certificates:
{chr(10).join(f'  - {certificate}' for certificate in certificates)}

## Polish Draft

{pl}

## English Draft

{en}

## CV Evidence Preview

{cv_preview}
"""
        path.write_text(md, encoding="utf-8")
        index_lines.append(f"{idx}. [{offer['title']}]({offer['url']}) — review file: `{path}`")

    index_path = REVIEWS_DIR / "content-index.md"
    index_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    print(index_path)
    print(index_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
