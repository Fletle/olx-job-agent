import argparse
import json
from pathlib import Path
from textwrap import dedent

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
REVIEWS_DIR = ROOT / "reviews"


def load_config() -> dict:
    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        return json.load(file)


def existing_path(path_text: str) -> str:
    if not path_text:
        return "none"
    path = Path(path_text)
    return str(path) if path.exists() else f"{path_text} (check path before use)"


def read_markdown_preview(path_text: str, limit: int = 1800) -> str:
    if not path_text:
        return "No Markdown CV configured."
    path = Path(path_text)
    if not path.exists():
        return f"Markdown CV not found: {path_text}"
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return f"Markdown CV is empty: {path_text}"
    return text[:limit]


def build_prompt(profile_name: str) -> str:
    config = load_config()
    search = config["search"]
    candidate = config["candidate"]
    application = config["application"]
    profiles = config["profiles"]

    if profile_name not in profiles:
        available = ", ".join(sorted(profiles))
        raise SystemExit(f"Unknown profile '{profile_name}'. Available profiles: {available}")

    profile = profiles[profile_name]
    keywords = profile.get("keywords") or search.get("keywords") or []
    cv_path = profile.get("cv") or candidate.get("default_cv")
    cv_markdown = profile.get("cv_markdown") or candidate.get("default_cv_markdown")
    certificates = candidate.get("certificates", [])
    certificate_markdown = candidate.get("certificate_markdown", [])

    return dedent(
        f"""
        Search OLX.pl job offers and prepare review-first applications.

        Constraints:
        - Do not submit applications without explicit user approval.
        - Use browser automation only for pages that require interaction.
        - Keep output bilingual: Polish and English.
        - Prefer offers in {search['location']}; remote offers are {'allowed' if search.get('remote_ok') else 'not allowed'}.
        - Review at most {search.get('max_offers', 25)} offers.

        Candidate:
        - Name: {candidate['name']}
        - CV folder: {existing_path(candidate['cv_folder'])}
        - Markdown CV folder: {existing_path(candidate.get('markdown_folder', ''))}
        - CV to attach: {existing_path(cv_path)}
        - CV Markdown to read: {existing_path(cv_markdown)}
        - Certificates: {', '.join(existing_path(path) for path in certificates) or 'none'}
        - Certificate Markdown files: {', '.join(existing_path(path) for path in certificate_markdown) or 'none'}
        - Portfolio: {existing_path(candidate.get('portfolio', ''))}

        Selected CV Markdown preview:
        {read_markdown_preview(cv_markdown)}

        Search profile:
        - Profile: {profile_name}
        - Keywords: {', '.join(keywords)}
        - Start URL: {search['olx_jobs_url']}

        For each strong match, produce a review packet with:
        1. Offer title, company, URL, location, salary if present.
        2. Why it matches the CV.
        3. Risks or missing requirements.
        4. Polish application message.
        5. English application message.
        6. Recommended CV/certificates to attach.

        Save review packets under: {REVIEWS_DIR}
        Ask the user before any submission.
        """
    ).strip()


def write_prompt(profile_name: str) -> Path:
    REVIEWS_DIR.mkdir(exist_ok=True)
    output_path = ROOT / f"prompt-{profile_name}.txt"
    output_path.write_text(build_prompt(profile_name) + "\n", encoding="utf-8")
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build application prompts for OLX.pl job applications.")
    parser.add_argument("command", choices=["prompt"], help="Command to run")
    parser.add_argument("--profile", default="it", help="Profile from config.json: content, it")
    args = parser.parse_args()

    if args.command == "prompt":
        output_path = write_prompt(args.profile)
        print(output_path)
        print(output_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
