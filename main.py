import os
import re
import json
import time
from datetime import datetime
import gspread
from google.oauth2.service_account import Credentials
from playwright.sync_api import sync_playwright

SPREADSHEET_ID = "1CdmmoWtn8wB19gz9LiEgojxHSCwUruEo1IM-5u6E2NM"
SHEET_NAME = "Central Data"


def connect_sheet():
    creds_json = os.environ.get("GOOGLE_CREDENTIALS")
    if not creds_json:
        raise ValueError("Environment variable GOOGLE_CREDENTIALS tidak ditemukan!")

    creds_dict = json.loads(creds_json)
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive"
    ]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(SPREADSHEET_ID).worksheet(SHEET_NAME)


def clean_phone(phone_raw: str) -> str:
    digits = re.sub(r"\D", "", str(phone_raw))
    if digits.startswith("62"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = digits[1:]
    return digits


def normalize_dob(dob_raw: str) -> str:
    """Mengubah format seperti '19th October, 2005' menjadi '2005-10-19'."""
    s = str(dob_raw).strip()
    if not s:
        return ""
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", s, flags=re.I).replace(",", "").strip()
    for fmt in ("%d %B %Y", "%d %b %Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            dt = datetime.strptime(cleaned, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


def dismiss_popups(page):
    """Menutup modal atau popup pengumuman/cookie yang menutupi halaman."""
    try:
        page.keyboard.press("Escape")
        time.sleep(0.4)

        modal = page.locator(".ant-modal-wrap").last
        if modal.is_visible(timeout=1000):
            close_btn = modal.locator(
                "button.ant-modal-close, "
                "button:has-text('Close'), "
                "button:has-text('Got it'), "
                "button:has-text('Accept'), "
                "button:has-text('Skip'), "
                "button:has-text('Later'), "
                "button:has-text('OK')"
            ).first
            if close_btn.is_visible(timeout=1000):
                close_btn.click(force=True)
                time.sleep(0.5)
    except Exception:
        pass


def select_from_select_or_custom(page, target_text: str, field_hint: str = "") -> bool:
    """Mencari dropdown/select berdasarkan teks opsi atau hint dan memilih opsi yang cocok."""
    target_text = target_text.strip()
    if not target_text:
        return False

    # 1. Coba <select> native / Select2 terlebih dahulu
    matched_native = page.evaluate(
        """({ targetText, fieldHint }) => {
            const selects = Array.from(document.querySelectorAll('select'));
            const lowerTarget = targetText.toLowerCase();
            const lowerHint = fieldHint.toLowerCase();

            const ordered = selects.sort((a, b) => {
                const aInfo = ((a.id || '') + ' ' + (a.name || '') + ' ' + (a.parentElement?.innerText || '')).toLowerCase();
                const bInfo = ((b.id || '') + ' ' + (b.name || '') + ' ' + (b.parentElement?.innerText || '')).toLowerCase();
                const aScore = lowerHint && aInfo.includes(lowerHint) ? 1 : 0;
                const bScore = lowerHint && bInfo.includes(lowerHint) ? 1 : 0;
                return bScore - aScore;
            });

            for (const sel of ordered) {
                let opt = Array.from(sel.options).find(o => (o.text || '').trim().toLowerCase() === lowerTarget);
                if (!opt) {
                    opt = Array.from(sel.options).find(o => (o.text || '').toLowerCase().includes(lowerTarget));
                }
                if (opt) {
                    sel.value = opt.value;
                    sel.dispatchEvent(new Event('input', { bubbles: true }));
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                    if (window.jQuery) {
                        window.jQuery(sel).val(opt.value).trigger('change');
                    }
                    return { id: sel.id, name: sel.name, text: (opt.text || '').trim() };
                }
            }
            return null;
        }""",
        {"targetText": target_text, "fieldHint": field_hint},
    )
    if matched_native:
        time.sleep(0.6)
        return True

    # 2. Coba custom dropdown (Ant Design / combobox)
    containers = page.locator("div.ant-select, [role='combobox']")
    if field_hint:
        hinted = page.locator("xpath=//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '" + field_hint.lower() + "')]/ancestor::*[self::div or self::section][1]//div[contains(@class,'ant-select') or @role='combobox']")
        if hinted.count() > 0:
            containers = hinted

    for i in range(containers.count()):
        box = containers.nth(i)
        if not box.is_visible():
            continue
        try:
            clickable = box.locator(".ant-select-selector").first
            if clickable.count() == 0:
                clickable = box
            clickable.scroll_into_view_if_needed()
            clickable.click(force=True)
            time.sleep(0.6)

            search_input = page.locator(
                ".ant-select-dropdown:visible input, "
                "[role='listbox']:visible input, "
                "input[type='search']:visible"
            ).first
            if search_input.count() > 0:
                search_input.fill("")
                search_input.type(target_text, delay=40)
            else:
                page.keyboard.type(target_text, delay=40)
            time.sleep(0.8)

            options = page.locator(
                ".ant-select-dropdown:visible .ant-select-item-option, "
                "[role='option']:visible, "
                ".select2-results__option:visible"
            )
            for j in range(options.count()):
                opt = options.nth(j)
                txt = (opt.inner_text() or "").strip()
                if target_text.lower() in txt.lower():
                    opt.click(force=True)
                    time.sleep(0.5)
                    return True

            page.keyboard.press("Escape")
            time.sleep(0.3)
        except Exception:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            continue

    return False


def get_smailpro_email(page) -> str:
    if "smailpro.com" not in page.url:
        page.goto("https://smailpro.com/", wait_until="domcontentloaded")
        time.sleep(3)

    for _ in range(15):
        email_input = page.locator("input[value*='@']").first
        if email_input.count() > 0:
            val = email_input.input_value().strip()
            if "@" in val:
                return val

        text_matches = page.locator("text=/[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\\.[a-zA-Z]{2,}/").all_inner_texts()
        for t in text_matches:
            t = t.strip()
            if "@" in t and "no-reply" not in t and "smailpro" not in t:
                return t
        time.sleep(1)

    raise RuntimeError("Gagal mengambil alamat email dari SmailPro.")


def create_new_smailpro_email(page):
    page.bring_to_front()
    if page.locator("ins[data-vignette-loaded='true'], iframe[id*='google_ads_iframe']").count() > 0:
        page.goto("https://smailpro.com/", wait_until="domcontentloaded")
        time.sleep(2.5)

    plus_btn = page.locator("button[title='Create temporary email'], button.bg-green-700, button.bg-green-500").first
    if plus_btn.count() == 0:
        plus_btn = page.locator("input[value*='@'] ~ button").last

    try:
        plus_btn.click(timeout=5000)
    except Exception:
        page.goto("https://smailpro.com/", wait_until="domcontentloaded")
        time.sleep(2.5)
        plus_btn = page.locator("button[title='Create temporary email'], button.bg-green-700, button.bg-green-500").first
        plus_btn.click(force=True)

    time.sleep(1)
    create_btn = page.locator("button:has-text('Create')").first
    create_btn.wait_for(state="visible", timeout=5000)
    create_btn.click(force=True)
    time.sleep(2.5)


def fetch_otp_from_smailpro(page, timeout_sec: int = 90) -> str:
    page.bring_to_front()
    start_time = time.time()

    while time.time() - start_time < timeout_sec:
        refresh_btn = page.locator("button:has(svg[data-icon='rotate']), button:has(svg.fa-sync), button:has(svg.fa-arrows-rotate)").first
        if refresh_btn.count() > 0:
            try:
                refresh_btn.click()
            except Exception:
                pass
        time.sleep(3)

        otp_mail_row = page.locator("text=/is your OTP for AIESEC Auth/i").first
        if otp_mail_row.count() > 0 and otp_mail_row.is_visible():
            row_text = otp_mail_row.inner_text()
            match = re.search(r"\b(\d{6})\b", row_text)
            if match:
                return match.group(1)

            otp_mail_row.click()
            time.sleep(2)
            modal_text = page.locator("body").inner_text()
            match_modal = re.search(r"\b(\d{3})\s*(\d{3})\b", modal_text)
            if match_modal:
                return f"{match_modal.group(1)}{match_modal.group(2)}"

    raise TimeoutError("OTP dari AIESEC tidak masuk dalam 90 detik.")


def process_row(context, smail_page, row_data: dict, debug_once: bool = False) -> str:
    aiesec_page = context.new_page()
    try:
        temp_email = get_smailpro_email(smail_page)
        print(f"   -> Menggunakan email: {temp_email}", flush=True)

        aiesec_page.goto("https://auth.aiesec.org/users/sign_in#login", wait_until="domcontentloaded")
        time.sleep(2)
        dismiss_popups(aiesec_page)

        email_field = None
        for attempt in range(3):
            if "accounts.google.com" in aiesec_page.url or "auth.aiesec.org" not in aiesec_page.url:
                aiesec_page.goto("https://auth.aiesec.org/users/sign_in#login", wait_until="domcontentloaded")
                time.sleep(2.5)
                dismiss_popups(aiesec_page)

            candidate_email = aiesec_page.locator("input[type='email'], input[placeholder*='Email' i], input[name*='email' i]").first
            try:
                candidate_email.wait_for(state="visible", timeout=15000)
                email_field = candidate_email
                break
            except Exception:
                if attempt == 2:
                    raise
                aiesec_page.reload(wait_until="domcontentloaded")
                time.sleep(2.5)
                dismiss_popups(aiesec_page)

        email_field.click()
        email_field.fill(temp_email)
        time.sleep(0.3)

        continue_btn = aiesec_page.get_by_role("button", name="Continue", exact=True)
        if continue_btn.count() == 0:
            continue_btn = aiesec_page.locator("button:has-text('Continue'):not(:has-text('Google'))").first
        continue_btn.click()
        time.sleep(2.5)

        if "accounts.google.com" in aiesec_page.url:
            raise RuntimeError("Halaman ter-redirect ke Google Sign-in, bukan halaman OTP email.")

        aiesec_page.get_by_text("Confirm your email", exact=False).or_(
            aiesec_page.locator("input[maxlength='1']").first
        ).first.wait_for(state="visible", timeout=20000)

        otp_code = fetch_otp_from_smailpro(smail_page)
        print(f"   -> OTP ditemukan: {otp_code}", flush=True)

        aiesec_page.bring_to_front()
        otp_inputs = aiesec_page.locator("input[maxlength='1']")
        if otp_inputs.count() >= 6:
            otp_inputs.first.click()
            for idx, digit in enumerate(otp_code[:6]):
                otp_inputs.nth(idx).fill(digit)
                time.sleep(0.1)
        else:
            fallback_input = aiesec_page.locator("input[type='tel'], input[type='text'], input[type='number']").first
            fallback_input.click()
            fallback_input.fill(otp_code)

        time.sleep(0.5)
        verify_btn = aiesec_page.get_by_role("button", name="Verify", exact=True)
        if verify_btn.count() == 0:
            verify_btn = aiesec_page.locator("button:has-text('Verify')").first
        verify_btn.click()

        aiesec_page.locator("text=/Create your AIESEC account/i").wait_for(state="visible", timeout=20000)
        time.sleep(1)

        if debug_once:
            signup_fields = aiesec_page.evaluate("""() => {
                return Array.from(document.querySelectorAll('select')).map(s => ({
                    id: s.id,
                    name: s.name,
                    opts: Array.from(s.options).slice(0, 6).map(o => o.text.trim())
                }));
            }""")
            print("   [DEBUG SIGNUP SELECTS]:", signup_fields, flush=True)

        aiesec_page.locator("input[placeholder*='First Name' i], input[name*='first' i]").first.fill(row_data["first_name"])
        aiesec_page.locator("input[placeholder*='Last Name' i], input[name*='last' i]").first.fill(row_data["last_name"])
        aiesec_page.locator("input[type='password'], input[placeholder*='Password' i], input[name*='password' i]").first.fill(row_data["password"])

        phone_input = aiesec_page.locator(
            "input[placeholder*='Phone' i], "
            "input[type='tel'], "
            "input[name*='phone' i], "
            "input[id*='phone' i]"
        ).first
        phone_input.wait_for(state="visible", timeout=15000)
        phone_input.fill(row_data["phone"])

        if select_from_select_or_custom(aiesec_page, "Indonesia", "country"):
            print("   -> Country dipilih: Indonesia", flush=True)
        time.sleep(1.0)

        if row_data["local_office"]:
            if select_from_select_or_custom(aiesec_page, row_data["local_office"], "lc"):
                print(f"   -> Local Office dipilih: {row_data['local_office']}", flush=True)
            else:
                print(f"   -> Local Office '{row_data['local_office']}' tidak ketemu", flush=True)
            time.sleep(0.6)

        if row_data["referral"]:
            if select_from_select_or_custom(aiesec_page, row_data["referral"], "referral"):
                print(f"   -> Referral dipilih: {row_data['referral']}", flush=True)
            else:
                print(f"   -> Referral '{row_data['referral']}' tidak ketemu", flush=True)

        aiesec_page.keyboard.press("Escape")
        time.sleep(0.3)

        terms_cb = aiesec_page.locator("#terms").first
        if terms_cb.count() == 0:
            checkboxes = aiesec_page.locator("input[type='checkbox']")
            terms_cb = checkboxes.nth(1) if checkboxes.count() >= 2 else checkboxes.first

        terms_cb.scroll_into_view_if_needed()
        time.sleep(0.3)
        if not terms_cb.is_checked():
            try:
                terms_cb.check(force=True)
            except Exception:
                pass

        terms_label = aiesec_page.locator("label[for='terms']").or_(
            aiesec_page.get_by_text("By signing up, I agree", exact=False)
        ).first
        if terms_label.count() > 0 and not terms_cb.is_checked():
            terms_label.scroll_into_view_if_needed()
            terms_label.click(force=True)

        aiesec_page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(0.6)

        finish_btn = aiesec_page.get_by_text("Finish Sign-up", exact=False).or_(
            aiesec_page.get_by_text("Finish Sign up", exact=False)
        ).or_(
            aiesec_page.locator("button[type='submit'], input[type='submit'], [role='button']").filter(
                has_text=re.compile(r"finish|sign.?up", re.I)
            )
        ).first

        finish_btn.scroll_into_view_if_needed()
        time.sleep(0.3)
        try:
            finish_btn.click(timeout=8000)
        except Exception:
            finish_btn.click(force=True)

        for _ in range(15):
            time.sleep(1)
            if "aiesec.org" in aiesec_page.url and "auth.aiesec.org" not in aiesec_page.url and "/auth?" not in aiesec_page.url:
                break

        time.sleep(2)

        aiesec_page.goto("https://aiesec.org/profile/edit", wait_until="domcontentloaded")
        time.sleep(4)
        dismiss_popups(aiesec_page)
        print(f"   -> Buka /profile/edit (URL: {aiesec_page.url})", flush=True)

        if debug_once and "aiesec.org/profile/edit" in aiesec_page.url:
            edit_dom = aiesec_page.evaluate("""() => {
                const main = document.querySelector('main') || document.body;
                const texts = Array.from(main.querySelectorAll('h1,h2,h3,h4,label,button,span'))
                    .map(el => (el.innerText || '').trim())
                    .filter(t => t && t.length < 50);
                const buttons = Array.from(main.querySelectorAll('button')).map((b, idx) => ({
                    idx,
                    txt: (b.innerText || '').trim(),
                    cls: b.className
                }));
                return { texts: texts.slice(0, 40), buttons };
            }""")
            print("   [DEBUG PROFILE EDIT DOM]:", edit_dom, flush=True)

        return temp_email

    finally:
        aiesec_page.close()


def main():
    sheet = connect_sheet()
    all_values = sheet.get_all_values()

    if len(all_values) < 4:
        print("Tidak ada data mulai baris 4.", flush=True)
        return

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        )
        context = browser.new_context(
            viewport={"width": 1366, "height": 768},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        smail_page = context.new_page()
        smail_page.goto("https://smailpro.com/", wait_until="domcontentloaded")
        time.sleep(3)

        debug_done = False

        for idx in range(3, len(all_values)):
            row_num = idx + 1
            row = all_values[idx]
            row += [""] * (15 - len(row))

            first_name = row[2].strip()
            last_name = row[3].strip()
            password = row[4].strip()
            phone = clean_phone(row[5])
            local_office = row[6].strip()
            referral = row[7].strip()
            dob = row[8].strip()
            status_j = row[9].strip().upper()
            gender = row[11].strip()
            skills = row[12].strip()
            levels = row[13].strip()

            if not first_name:
                continue

            if status_j == "TRUE":
                print(f"[Row {row_num}] {first_name} sudah TRUE, dilewati.", flush=True)
                continue

            print(f"\n[Row {row_num}] Memproses: {first_name} {last_name}...", flush=True)
            row_data = {
                "first_name": first_name,
                "last_name": last_name,
                "password": password,
                "phone": phone,
                "local_office": local_office,
                "referral": referral,
                "dob": dob,
                "gender": gender,
                "skills": skills,
                "levels": levels,
            }

            try:
                created_email = process_row(context, smail_page, row_data, debug_once=(not debug_done))
                debug_done = True

                sheet.update_acell(f"J{row_num}", "TRUE")
                sheet.update_acell(f"O{row_num}", created_email)
                print(f"[Row {row_num}] SUKSES! J{row_num}=TRUE, O{row_num}={created_email}", flush=True)

                create_new_smailpro_email(smail_page)

            except Exception as e:
                print(f"[Row {row_num}] GAGAL: {e}", flush=True)
                break

        browser.close()


if __name__ == "__main__":
    main()
