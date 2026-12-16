import argparse
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
STATE_DIR = ROOT / "state"
LEDGER_PATH = STATE_DIR / "ledger.json"
CDP_VERSION_URL = "http://127.0.0.1:9222/json/version"

STATUS_READY = "ready-to-send"
STATUS_SENT = "sent"
STATUS_DONE_MANUALLY = "done-manually"
STATUS_ALREADY_SENT = "already-sent"
STATUS_DUPLICATE = "duplicate-skip"
STATUS_BLOCKED_LOGIN = "blocked-login"
STATUS_PARTIAL = "partial"

TERMINAL_LEDGER_STATUSES = {
    STATUS_READY,
    STATUS_SENT,
    STATUS_DONE_MANUALLY,
    STATUS_DUPLICATE,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_state() -> None:
    STATE_DIR.mkdir(exist_ok=True)
    if not LEDGER_PATH.exists():
        LEDGER_PATH.write_text("[]\n", encoding="utf-8")


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_config() -> dict:
    return load_json(CONFIG_PATH, {})


def load_ledger() -> list[dict]:
    ensure_state()
    rows = load_json(LEDGER_PATH, [])
    changed = False
    normalized = []
    for row in rows:
        row = dict(row)
        url = row.get("url") or row.get("listing_key") or ""
        source = row.get("listing_key") or url
        if "page_kind" not in row:
            row["page_kind"] = page_kind(url, source)
            changed = True
        if "reason" not in row:
            status = row.get("status", "")
            default_reason = {
                STATUS_READY: f"{row['page_kind']}:legacy-ready",
                STATUS_SENT: "legacy-sent",
                STATUS_DONE_MANUALLY: "legacy-manual-done",
                STATUS_BLOCKED_LOGIN: "legacy-login-block",
                STATUS_PARTIAL: f"{row['page_kind']}:legacy-partial",
            }.get(status, "legacy")
            row["reason"] = default_reason
            changed = True
        normalized.append(row)
    if changed:
        save_json(LEDGER_PATH, normalized)
    return normalized


def save_ledger(rows: list[dict]) -> None:
    ensure_state()
    save_json(LEDGER_PATH, rows)


def normalize_apply_url(url: str) -> str:
    return re.sub(r"([?&])(ad_applied|ad_visited|application_status|applicationId)=[^&]+", "", url).rstrip("?&")


def upsert_ledger(entry: dict) -> dict:
    rows = load_ledger()
    key = entry["listing_key"]
    for row in rows:
        if row.get("listing_key") == key:
            row.update(entry)
            row["updated_at"] = now_iso()
            save_ledger(rows)
            return row
    entry = dict(entry)
    entry.setdefault("created_at", now_iso())
    entry["updated_at"] = now_iso()
    rows.append(entry)
    save_ledger(rows)
    return entry


def get_ledger_entry(listing_key: str) -> dict | None:
    for row in load_ledger():
        if row.get("listing_key") == listing_key:
            return row
    return None


def page_kind(page_url: str, source_listing_url: str | None = None) -> str:
    active = page_url.lower()
    source = (source_listing_url or page_url).lower()
    if "login.olx.pl" in active:
        return "olx-login"
    if "olx.pl" in active and "/oferta/praca/" in active:
        return "olx-listing"
    if "olx.pl" in active and "/aplikuj/" in active:
        return "olx-apply"
    if "olx.pl" not in active and "olx.pl" in source:
        return "external-form"
    return "other"


def derive_result_status(*, has_apply_button: bool, message_len: int, page_url: str, source_listing_url: str | None = None) -> tuple[str, str]:
    kind = page_kind(page_url, source_listing_url)
    if message_len and has_apply_button:
        return STATUS_READY, f"{kind}:message+submit-present"
    if not message_len and has_apply_button:
        return STATUS_PARTIAL, f"{kind}:submit-present-message-missing"
    if message_len and not has_apply_button:
        return STATUS_PARTIAL, f"{kind}:message-present-submit-missing"
    return STATUS_PARTIAL, f"{kind}:message-missing-submit-missing"


def infer_role_type(title: str, body: str) -> str:
    text = f"{title}\n{body}".lower()
    if any(x in text for x in ["hr", "rekruter", "kadry"]):
        return "hr"
    if any(x in text for x in ["content", "social media", "video", "tiktok", "creator", "marketing"]):
        return "content"
    if any(x in text for x in ["obsługa klienta", "doradca", "sprzedawca", "sprzedaży", "wyspie handlowej", "salonie", "sklepie", "recepcj"]):
        return "retail"
    if any(x in text for x in ["magazyn", "warehouse"]):
        return "warehouse"
    return "general"


def is_probably_english(title: str, body: str) -> bool:
    text = f"{title}\n{body}".lower()
    english_markers = ["english", "remote in poland", "content writer", "customer support", "marketing", "join our team"]
    polish_markers = ["wynagrodzenie", "umowa", "dyspozycyjność", "warszawa", "aplikuj", "obsługa klienta"]
    en = sum(1 for x in english_markers if x in text)
    pl = sum(1 for x in polish_markers if x in text)
    return en > pl


def attachment_package(config: dict, role_type: str, english_offer: bool) -> dict:
    candidate = config["candidate"]
    certs = candidate["certificates"]
    english_cert = certs[1] if len(certs) > 1 else certs[0]
    polish_cert = certs[0]
    retail_cv = "./cvs/retail/CV.pdf"
    hr_cv = config["profiles"]["hr"]["cv"]
    general_cv = candidate["default_cv"]
    portfolio = candidate.get("portfolio")
    if role_type == "hr":
        cv = hr_cv
    elif role_type in {"retail", "warehouse", "customer_service"}:
        cv = retail_cv
    else:
        cv = general_cv
    cert = english_cert if english_offer else polish_cert
    extra = []
    if role_type == "content" and portfolio:
        extra.append(portfolio)
    return {"cv": cv, "cert": cert, "extra": extra}


def build_message(title: str, body: str, role_type: str, english_offer: bool, student: bool = True) -> str:
    if english_offer:
        student_line = "I am a student, so I fit flexible schedules well.\n\n" if student else ""
        if role_type == "content":
            return (
                "Hello,\n\n"
                f"I would be glad to join your team for the role of {title}. "
                "My background combines communication, content work, AI tools, and practical discipline in day-to-day execution.\n\n"
                f"{student_line}"
                "I can support the team by creating clear, useful content, learning fast, staying organized, and helping maintain consistent output quality. "
                "I focus on being reliable, practical, and easy to work with.\n\n"
                "I would be happy to discuss how I can contribute.\n\n"
                "Your Name"
            )
        return (
            "Hello,\n\n"
            f"I would be glad to join your team for the role of {title}. "
            "I work well with people, learn quickly, and stay calm and organized in customer-facing environments.\n\n"
            f"{student_line}"
            "I can support your team through reliable customer service, clear communication, and consistent day-to-day execution.\n\n"
            "I would be happy to discuss my application.\n\n"
            "Your Name"
        )

    student_line = "Jestem studentem, więc dobrze pasuję do elastycznego grafiku i ofert wymagających statusu studenta.\n\n" if student else ""
    if role_type == "content":
        return (
            "Dzień dobry,\n\n"
            f"chętnie dołączę do zespołu na stanowisku {title}. "
            "Dobrze odnajduję się w zadaniach wymagających komunikacji, kreatywności, dobrej organizacji i systematycznej pracy.\n\n"
            f"{student_line}"
            "Mogę wesprzeć zespół w tworzeniu materiałów, sprawnej realizacji zadań, utrzymaniu jakości pracy i szybkim wdrażaniu się w nowe procesy. "
            "Zależy mi na tym, żeby dawać realne wsparcie, a nie tylko formalnie spełniać obowiązki.\n\n"
            "Chętnie porozmawiam na spotkaniu.\n\n"
            "Your Name"
        )
    if role_type == "hr":
        return (
            "Dzień dobry,\n\n"
            f"chętnie dołączę do zespołu na stanowisku {title}. "
            "Dobrze odnajduję się w pracy wymagającej komunikacji, organizacji i odpowiedzialnego podejścia do ludzi oraz procesów.\n\n"
            f"{student_line}"
            "Mogę wesprzeć zespół w kontakcie z kandydatami, porządkowaniu informacji, bieżącej administracji i sprawnej codziennej współpracy.\n\n"
            "Chętnie porozmawiam na spotkaniu.\n\n"
            "Your Name"
        )
    return (
        "Dzień dobry,\n\n"
        f"chętnie dołączę do zespołu na stanowisku {title}. "
        "Dobrze odnajduję się w pracy z klientem, szybko się uczę i potrafię działać spokojnie oraz odpowiedzialnie.\n\n"
        f"{student_line}"
        "Mogę wesprzeć zespół w codziennej obsłudze klientów, dbaniu o porządek, dobrą atmosferę i sprawną realizację bieżących zadań.\n\n"
        "Chętnie porozmawiam na spotkaniu.\n\n"
        "Your Name"
    )


class ChromeWorker:
    def __enter__(self):
        meta = json.load(urllib.request.urlopen(CDP_VERSION_URL))
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.connect_over_cdp(meta["webSocketDebuggerUrl"])
        self.context = self.browser.contexts[0]
        return self

    def __exit__(self, exc_type, exc, tb):
        # Important: do NOT call browser.close() here.
        # This worker attaches to the user's live Chrome over CDP; closing the
        # Browser object can close or disturb the real browser session.
        self.playwright.stop()

    def pages(self):
        return self.context.pages


def page_text(page, limit: int = 3500) -> str:
    try:
        return page.locator("body").inner_text(timeout=5000)[:limit]
    except Exception:
        return ""


def audit_tabs() -> list[dict]:
    rows = []
    with ChromeWorker() as worker:
        for i, page in enumerate(worker.pages()):
            title = page.title()
            url = page.url
            body = page_text(page, 1400)
            status = "open"
            if "Twoja aplikacja została wysłana" in body or "ad_applied=1" in url or "/applied/" in url:
                status = STATUS_SENT
            elif "/aplikuj/" in url and "Aplikuj" in body:
                status = "ready_or_editing"
            elif "login.olx.pl" in url:
                status = STATUS_BLOCKED_LOGIN
            elif page_kind(url) == "external-form":
                status = "external-form"
            elif "chrome://new-tab-page/" in url:
                status = "blank"
            rows.append({"index": i, "title": title, "url": url, "status": status, "page_kind": page_kind(url)})
    return rows


def find_page(match: str):
    match_low = match.lower()
    with ChromeWorker() as worker:
        for page in worker.pages():
            title = page.title()
            url = page.url
            body = page_text(page, 2000)
            blob = f"{title}\n{url}\n{body}".lower()
            if match_low in blob:
                return worker, page
    raise SystemExit(f"No open page matched: {match}")


def prepare_form_page(page, mode: str = "manual-send", source_listing_url: str | None = None) -> dict:
    if mode != "manual-send":
        raise SystemExit("This prototype only supports manual-send. It will not submit forms.")
    config = load_config()
    title = page.title()
    body = page_text(page, 5000)
    role_type = infer_role_type(title, body)
    english_offer = is_probably_english(title, body)
    pkg = attachment_package(config, role_type, english_offer)
    listing_key = normalize_apply_url(source_listing_url or page.url)

    existing = get_ledger_entry(listing_key)
    if existing and existing.get("status") in TERMINAL_LEDGER_STATUSES:
        return {
            "title": title,
            "url": page.url,
            "source_listing_url": source_listing_url,
            "status": STATUS_DUPLICATE,
            "reason": f"already_in_ledger:{existing['status']}",
            "package": pkg,
            "ledger": existing,
        }

    login_required = 'login.olx.pl' in page.url or 'Zaloguj się' in title or 'Załóż konto' in body
    if login_required:
        entry = upsert_ledger({
            "listing_key": listing_key,
            "title": title,
            "url": source_listing_url or page.url,
            "status": STATUS_BLOCKED_LOGIN,
            "mode": mode,
            "role_type": role_type,
            "english_offer": english_offer,
            "cv": pkg["cv"],
            "cert": pkg["cert"],
            "message_len": 0,
            "page_kind": page_kind(page.url, source_listing_url),
            "reason": "login_required",
            "notes": "login_required",
        })
        return {
            "title": title,
            "url": page.url,
            "source_listing_url": source_listing_url,
            "status": STATUS_BLOCKED_LOGIN,
            "reason": "login_required",
            "package": pkg,
            "ledger": entry,
        }

    message = build_message(title, body, role_type, english_offer, student=True)

    page.bring_to_front()
    page.wait_for_timeout(500)

    filled_message = False
    try:
        ta = page.locator('textarea[name="message"]')
        if ta.count():
            ta.first.fill(message)
            filled_message = True
        else:
            generic_ta = page.locator('textarea')
            if generic_ta.count():
                generic_ta.first.fill(message)
                filled_message = True
    except Exception:
        filled_message = False

    cert_upload = "not_attempted"
    try:
        with page.expect_file_chooser(timeout=2500) as fc_info:
            page.get_by_role('button', name=re.compile('Dołącz dokument|Attach|Upload', re.I)).first.click(timeout=2500)
        fc_info.value.set_files(pkg['cert'])
        page.wait_for_timeout(2500)
        cert_upload = 'file_chooser_ok'
    except Exception:
        try:
            inputs = page.locator('input[type="file"]')
            if inputs.count() >= 2:
                inputs.nth(1).set_input_files(pkg['cert'])
                page.wait_for_timeout(2500)
                cert_upload = 'secondary_input_ok'
            elif inputs.count() == 1:
                cert_upload = 'cv_input_only'
            else:
                cert_upload = 'no_file_input'
        except Exception as exc:
            cert_upload = f'failed:{exc}'

    state = page.evaluate('''() => {
      const textareas = Array.from(document.querySelectorAll('textarea'));
      const messageValue = textareas.length ? (textareas[0].value || '') : '';
      const body = document.body ? document.body.innerText.slice(0, 3000) : '';
      const hasApplyButton = Array.from(document.querySelectorAll('button,input[type="button"],input[type="submit"]')).some(el => /aplikuj|wyślij|apply|submit/i.test((el.innerText || el.value || '').trim()));
      return {
        messageLen: messageValue.length,
        hasSignature: messageValue.includes('Your Name'),
        hasApplyButton,
        body
      };
    }''')

    result_status, result_reason = derive_result_status(
        has_apply_button=state["hasApplyButton"],
        message_len=state["messageLen"],
        page_url=page.url,
        source_listing_url=source_listing_url,
    )

    entry = upsert_ledger({
        "listing_key": listing_key,
        "title": title,
        "url": source_listing_url or page.url,
        "status": result_status,
        "mode": mode,
        "role_type": role_type,
        "english_offer": english_offer,
        "cv": pkg["cv"],
        "cert": pkg["cert"],
        "message_len": state["messageLen"],
        "page_kind": page_kind(page.url, source_listing_url),
        "reason": result_reason,
        "notes": cert_upload,
    })

    return {
        "title": title,
        "url": page.url,
        "source_listing_url": source_listing_url,
        "role_type": role_type,
        "english_offer": english_offer,
        "package": pkg,
        "filled_message": filled_message,
        "cert_upload": cert_upload,
        "verification": state,
        "ledger": entry,
    }


def prepare_open_form(match: str, mode: str = "manual-send") -> dict:
    with ChromeWorker() as worker:
        page = None
        match_low = match.lower()
        for candidate in worker.pages():
            blob = f"{candidate.title()}\n{candidate.url}\n{page_text(candidate, 1200)}".lower()
            if match_low in blob:
                page = candidate
                break
        if page is None:
            raise SystemExit(f"No open page matched: {match}")
        return prepare_form_page(page, mode=mode)


def prepare_listing(url: str, mode: str = "manual-send") -> dict:
    existing = get_ledger_entry(normalize_apply_url(url))
    if existing and existing.get("status") in TERMINAL_LEDGER_STATUSES:
        return {
            'title': existing.get('title', url),
            'url': url,
            'status': STATUS_DUPLICATE,
            'reason': f"already_in_ledger:{existing['status']}",
            'ledger': existing,
        }
    with ChromeWorker() as worker:
        page = worker.context.new_page()
        page.goto(url, wait_until='domcontentloaded', timeout=90000)
        page.wait_for_timeout(4000)
        listing_title = page.title()
        listing_body = page_text(page, 2500)
        if 'Twoja aplikacja została wysłana' in listing_body:
            entry = upsert_ledger({
                'listing_key': normalize_apply_url(url),
                'title': listing_title,
                'url': url,
                'status': STATUS_SENT,
                'mode': mode,
                'role_type': infer_role_type(listing_title, listing_body),
                'english_offer': is_probably_english(listing_title, listing_body),
                'cv': '',
                'cert': '',
                'message_len': 0,
                'page_kind': page_kind(page.url, url),
                'reason': 'listing_already_sent',
                'notes': 'listing_shows_sent_state',
            })
            return {
                'title': listing_title,
                'url': page.url,
                'status': STATUS_ALREADY_SENT,
                'message': 'Listing already shows sent state; skipped.',
                'ledger': entry,
            }
        before = [p.url for p in worker.pages()]
        page.get_by_role('link', name=re.compile('Aplikuj|Aplikuj teraz|Apply', re.I)).first.click(timeout=8000)
        page.wait_for_timeout(6000)
        new_pages = [p for p in worker.pages() if p.url not in before]
        target = new_pages[-1] if new_pages else page
        return prepare_form_page(target, mode=mode, source_listing_url=url)


def mark_manual(url: str, note: str = "") -> dict:
    listing_key = normalize_apply_url(url)
    existing = get_ledger_entry(listing_key)
    entry = upsert_ledger({
        'listing_key': listing_key,
        'title': existing.get('title', url) if existing else url,
        'url': url,
        'status': STATUS_DONE_MANUALLY,
        'mode': 'manual-send',
        'role_type': existing.get('role_type', 'general') if existing else 'general',
        'english_offer': existing.get('english_offer', False) if existing else False,
        'cv': existing.get('cv', '') if existing else '',
        'cert': existing.get('cert', '') if existing else '',
        'message_len': existing.get('message_len', 0) if existing else 0,
        'page_kind': existing.get('page_kind', page_kind(url, url)) if existing else page_kind(url, url),
        'reason': 'manual_done',
        'notes': note or 'marked_done_manually',
    })
    return entry


def main() -> None:
    parser = argparse.ArgumentParser(description='OLX orchestrator prototype for manual-send job applications.')
    sub = parser.add_subparsers(dest='command', required=True)

    sub.add_parser('audit-tabs')
    sub.add_parser('ledger')

    p1 = sub.add_parser('prepare-open-form')
    p1.add_argument('--match', required=True)
    p1.add_argument('--mode', default='manual-send')

    p2 = sub.add_parser('prepare-listing')
    p2.add_argument('--url', required=True)
    p2.add_argument('--mode', default='manual-send')

    p3 = sub.add_parser('mark-manual')
    p3.add_argument('--url', required=True)
    p3.add_argument('--note', default='')

    args = parser.parse_args()
    if args.command == 'audit-tabs':
        print(json.dumps(audit_tabs(), ensure_ascii=False, indent=2))
    elif args.command == 'ledger':
        print(json.dumps(load_ledger(), ensure_ascii=False, indent=2))
    elif args.command == 'prepare-open-form':
        print(json.dumps(prepare_open_form(args.match, mode=args.mode), ensure_ascii=False, indent=2))
    elif args.command == 'prepare-listing':
        print(json.dumps(prepare_listing(args.url, mode=args.mode), ensure_ascii=False, indent=2))
    elif args.command == 'mark-manual':
        print(json.dumps(mark_manual(args.url, note=args.note), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
