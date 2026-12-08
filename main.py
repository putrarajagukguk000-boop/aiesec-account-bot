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
MAX_ROWS_PER_RUN = 1  # Batasi 1 baris untuk pengujian terukur; ubah ke None untuk batch penuh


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


def norm(value: str) -> str:
    return " ".join(str(value or "").split()).casefold()


def exact_option(options: list[str], expected: str) -> str:
    wanted = norm(expected)
    matches = [opt for opt in options if norm(opt) == wanted]
    if len(matches) != 1:
        raise RuntimeError(
            f"Opsi tidak unik/tidak ditemukan: {expected!r}; tersedia={options[:25]}"
        )
    return matches[0]


def clean_phone(phone_raw: str) -> str:
    digits = re.sub(r"\D", "", str(phone_raw))
    if digits.startswith("62"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = digits[1:]
    return digits


def normalize_dob(dob_raw: str) -> str:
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


def dump_controls(page, label: str):
    data = page.evaluate("""
    () => [...document.querySelectorAll(
      'select,input,button,[role="combobox"],[role="option"]'
    )].map((el, i) => ({
      i,
      tag: el.tagName,
      id: el.id,
      name: el.getAttribute('name'),
      role: el.getAttribute('role'),
      cls: (el.className || '').toString().slice(0, 60),
      text: (el.innerText || el.value || '').trim().slice(0, 80),
      visible: !!(el.offsetWidth || el.offsetHeight)
    }))
    """)
    print(f"[DOM:{label}] {json.dumps(data, ensure_ascii=False)}", flush=True)


def attach_network_log(page):
    page.on(
        "request",
        lambda r: print(f"[REQ] {r.method} {r.url}", flush=True)
        if any(x in r.url.lower() for x in ("profile", "skill", "user", "lc", "entity"))
        else None,
    )
    page.on(
        "response",
        lambda r: print(f"[RESP] {r.status} {r.url}", flush=True)
        if r.status >= 400
        else None,
    )


def dismiss_popups(page):
    try:
        page.keyboard.press("Escape")
        time.sleep(0.3)
        modal = page.locator(".ant-modal-wrap:visible").last
        if modal.count() > 0:
            close_btn = modal.locator(
                "button.ant-modal-close, button:has-text('Close'), button:has-text('Got it'), "
                "button:has-text('Accept'), button:has-text('Skip'), button:has-text('Later'), button:has-text('OK')"
            ).first
            if close_btn.count() > 0:
                close_btn.click(timeout=2000)
                time.sleep(0.4)
    except Exception:
        pass


def select_verified_select2(page, select_id: str, expected_text: str, field_name: str):
    expected_text = expected_text.strip()
    if not expected_text:
        return

    # Tunggu opsi pada <select> selesai dimuat (misalnya AJAX setelah ganti Country)
    page.wait_for_function(
        """(id) => {
            const el = document.getElementById(id);
            return el && el.options && el.options.length > 1;
        }""",
        arg=select_id,
        timeout=15000,
    )

    container = page.locator(f"#select2-{select_id}-container").first
    if container.count() == 0:
        raise RuntimeError(f"Select2 container #select2-{select_id}-container tidak ditemukan untuk {field_name}.")

    container.scroll_into_view_if_needed()
    container.click()
    time.sleep(0.5)

    search_field = page.locator(".select2-container--open .select2-search__field").first
    if search_field.count() > 0:
        search_field.fill("")
        search_field.type(expected_text, delay=35)
        time.sleep(0.8)

    option_nodes = page.locator(".select2-results__option:not(.select2-results__message)")
    available_texts = [
        (option_nodes.nth(i).inner_text() or "").strip()
        for i in range(option_nodes.count())
    ]
    exact_text = exact_option(available_texts, expected_text)

    for i in range(option_nodes.count()):
        node = option_nodes.nth(i)
        if norm(node.inner_text()) == norm(exact_text):
            node.click()
            break

    time.sleep(0.6)
    displayed = (container.inner_text() or "").strip()
    if norm(displayed) != norm(exact_text):
        raise RuntimeError(
            f"Verifikasi gagal untuk {field_name}: diharapkan {exact_text!r}, terbaca {displayed!r}."
        )
    print(f"   -> {field_name} terverifikasi: {displayed}", flush=True)


def select_verified_ant_dropdown(container, expected_text: str, field_name: str):
    expected_text = expected_text.strip()
    if not expected_text:
        return

    page = container.page
    selector = container.locator(".ant-select-selector").first
    if selector.count() == 0:
        selector = container

    selector.scroll_into_view_if_needed()
    selector.click()
    time.sleep(0.5)

    search_input = selector.locator("input").first
    if search_input.count() > 0:
        try:
            search_input.fill("")
            search_input.type(expected_text, delay=35)
            time.sleep(0.8)
        except Exception:
            pass

    option_nodes = page.locator(".ant-select-dropdown:visible .ant-select-item-option")
    available_texts = [
        (option_nodes.nth(i).inner_text() or "").strip()
        for i in range(option_nodes.count())
    ]
    exact_text = exact_option(available_texts, expected_text)

    for i in range(option_nodes.count()):
        node = option_nodes.nth(i)
        if norm(node.inner_text()) == norm(exact_text):
            node.click()
            break

    time.sleep(0.5)
    selected_item = container.locator(".ant-select-selection-item").first
    displayed = (
        selected_item.inner_text() if selected_item.count() > 0 else container.inner_text() or ""
    ).strip()

    if norm(displayed) != norm(exact_text):
        raise RuntimeError(
            f"Verifikasi gagal untuk {field_name}: diharapkan {exact_text!r}, terbaca {displayed!r}."
        )
    print(f"   -> {field_name} terverifikasi: {displayed}", flush=True)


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
        time.sleep(1)
    raise RuntimeError("Gagal mengambil alamat email dari SmailPro.")


def create_new_smailpro_email(page):
    page.bring_to_front()
    page.goto("https://smailpro.com/", wait_until="domcontentloaded")
    time.sleep(2.5)
    plus_btn = page.locator("button[title='Create temporary email'], button.bg-green-700, button.bg-green-500").first
    if plus_btn.count() == 0:
        plus_btn = page.locator("input[value*='@'] ~ button").last
    plus_btn.click()
    time.sleep(1)
    create_btn = page.locator("button:has-text('Create')").first
    create_btn.wait_for(state="visible", timeout=5000)
    create_btn.click()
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
            match = re.search(r"\b(\d{6})\b", otp_mail_row.inner_text())
            if match:
                return match.group(1)
            otp_mail_row.click()
            time.sleep(2)
            match_modal = re.search(r"\b(\d{3})\s*(\d{3})\b", page.locator("body").inner_text())
            if match_modal:
                return f"{match_modal.group(1)}{match_modal.group(2)}"
    raise TimeoutError("OTP dari AIESEC tidak masuk dalam 90 detik.")


def commit_sheet_success(sheet, row_num: int, email: str):
    """Satu-satunya gerbang yang menulis status sukses J=TRUE setelah semua verifikasi lolos."""
    sheet.update_acell(f"J{row_num}", "TRUE")
    sheet.update_acell(f"O{row_num}", email)
    sheet.update_acell(f"P{row_num}", "SUCCESS")


def commit_sheet_failure(sheet, row_num: int, reason_code: str):
    sheet.update_acell(f"P{row_num}", reason_code[:120])


def process_row(context, smail_page, row_data: dict) -> str:
    aiesec_page = context.new_page()
    attach_network_log(aiesec_page)
    try:
        temp_email = get_smailpro_email(smail_page)
        print(f"   -> Menggunakan email: {temp_email}", flush=True)

        # 1. Auth Sign-Up
        aiesec_page.goto("https://auth.aiesec.org/users/sign_in#login", wait_until="domcontentloaded")
        time.sleep(2)
        dismiss_popups(aiesec_page)

        email_field = aiesec_page.locator("input[type='email'], input[placeholder*='Email' i], input[name*='email' i]").first
        email_field.wait_for(state="visible", timeout=15000)
        email_field.fill(temp_email)

        aiesec_page.locator("button:has-text('Continue'):not(:has-text('Google'))").first.click()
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
                time.sleep(0.08)
        else:
            aiesec_page.locator("input[type='tel'], input[type='text'], input[type='number']").first.fill(otp_code)

        aiesec_page.locator("button:has-text('Verify')").first.click()
        aiesec_page.locator("text=/Create your AIESEC account/i").wait_for(state="visible", timeout=20000)
        time.sleep(1)

        dump_controls(aiesec_page, "SIGNUP_FORM")

        aiesec_page.locator("input[placeholder*='First Name' i], input[name*='first' i]").first.fill(row_data["first_name"])
        aiesec_page.locator("input[placeholder*='Last Name' i], input[name*='last' i]").first.fill(row_data["last_name"])
        aiesec_page.locator("input[type='password'], input[placeholder*='Password' i], input[name*='password' i]").first.fill(row_data["password"])
        aiesec_page.locator("input[placeholder*='Phone' i], input[type='tel'], input[name*='phone' i]").first.fill(row_data["phone"])

        select_verified_select2(aiesec_page, "country", "Indonesia", "Country")

        if row_data["local_office"]:
            select_verified_select2(aiesec_page, "lc_dropdown", row_data["local_office"], "Local Office")

        if row_data["referral"]:
            ref_select_id = aiesec_page.evaluate("""() => {
                const s = Array.from(document.querySelectorAll('select')).find(el =>
                    ((el.id || '') + ' ' + (el.name || '')).toLowerCase().includes('referral')
                );
                return s ? s.id : null;
            }""")
            if not ref_select_id:
                raise RuntimeError("SIGNUP_REFERRAL_SELECT_NOT_FOUND")
            select_verified_select2(aiesec_page, ref_select_id, row_data["referral"], "Referral")

        terms_cb = aiesec_page.locator("#terms").first
        if not terms_cb.is_checked():
            terms_cb.check()

        finish_btn = aiesec_page.locator("button[type='submit'], input[type='submit'], button").filter(
            has_text=re.compile(r"finish\s*sign.?up", re.I)
        ).first
        finish_btn.click()

        # 2. Validate Authenticated Session
        for _ in range(25):
            time.sleep(1)
            if "aiesec.org" in aiesec_page.url and "auth.aiesec.org" not in aiesec_page.url and "/auth" not in aiesec_page.url:
                break
        else:
            raise RuntimeError(f"AUTH_REDIRECT_TIMEOUT: {aiesec_page.url}")

        # 3. Open Profile & Dump Before Modal
        aiesec_page.goto("https://aiesec.org/profile/edit", wait_until="networkidle")
        time.sleep(2)
        dismiss_popups(aiesec_page)

        if "auth.aiesec.org" in aiesec_page.url or "aiesec.org/profile/edit" not in aiesec_page.url:
            raise RuntimeError(f"SESSION_EXPIRED_ON_PROFILE: {aiesec_page.url}")

        dump_controls(aiesec_page, "PROFILE_BEFORE_EDIT")

        # 4. Save & Verify Profile Details
        profile_heading = aiesec_page.locator("main h1, main h2, main h3, main h4, main div, main span").filter(
            has_text=re.compile(r"^\s*Profile Details\s*$", re.I)
        ).first
        if profile_heading.count() == 0:
            raise RuntimeError("PROFILE_DETAILS_HEADING_NOT_FOUND")

        profile_card = profile_heading.locator("xpath=ancestor::*[.//*[local-name()='svg']][2]").first
        profile_card.locator("button:has(svg)").locator("visible=true").first.click()
        time.sleep(1.2)
        dump_controls(aiesec_page, "PROFILE_MODAL_OPEN")

        if row_data["gender"]:
            g_lbl = aiesec_page.locator("main label, main span, main div").filter(has_text=re.compile(r"^\s*Gender\s*$", re.I)).first
            g_item = g_lbl.locator("xpath=ancestor::*[contains(@class,'ant-form-item') or .//*[contains(@class,'ant-select')]][1]").first
            select_verified_ant_dropdown(g_item.locator("div.ant-select").first, row_data["gender"], "Gender")

        if row_data["dob"]:
            dob_formatted = normalize_dob(row_data["dob"])
            dob_lbl = aiesec_page.locator("main label, main span, main div").filter(has_text=re.compile(r"Date of Birth|Birth", re.I)).first
            dob_item = dob_lbl.locator("xpath=ancestor::*[contains(@class,'ant-form-item') or .//input][1]").first
            dob_input = dob_item.locator("input").first
            dob_input.click()
            dob_input.fill("")
            dob_input.type(dob_formatted, delay=35)
            aiesec_page.keyboard.press("Enter")
            time.sleep(0.4)
            if not dob_input.input_value().strip():
                raise RuntimeError("PROFILE_DOB_NOT_FILLED")

        nat_lbl = aiesec_page.locator("main label, main span, main div").filter(has_text=re.compile(r"^\s*Nationality\s*$", re.I)).first
        nat_item = nat_lbl.locator("xpath=ancestor::*[contains(@class,'ant-form-item') or .//*[contains(@class,'ant-select')]][1]").first
        select_verified_ant_dropdown(nat_item.locator("div.ant-select").first, "Indonesia", "Nationality")

        aiesec_page.locator("main button:has-text('Save')").locator("visible=true").first.click()
        time.sleep(2.5)

        # Verifikasi ulang teks tampil di halaman setelah Save Profile Details
        body_after_profile = aiesec_page.locator("main").inner_text()
        if "Indonesia" not in body_after_profile:
            raise RuntimeError("PROFILE_NATIONALITY_NOT_VERIFIED_AFTER_SAVE")

        # 5. Save & Verify Skills
        skills_list = [s.strip() for s in row_data["skills"].split(",") if s.strip()]
        levels_list = [l.strip() for l in row_data["levels"].split(",") if l.strip()]

        if skills_list:
            skills_heading = aiesec_page.locator("main h1, main h2, main h3, main h4, main div, main span").filter(
                has_text=re.compile(r"^\s*Skills\s*$", re.I)
            ).first
            if skills_heading.count() == 0:
                raise RuntimeError("SKILLS_HEADING_NOT_FOUND")

            skills_card = skills_heading.locator("xpath=ancestor::*[.//*[local-name()='svg']][2]").first
            skills_card.locator("button:has(svg)").locator("visible=true").first.click()
            time.sleep(1.2)
            dump_controls(aiesec_page, "SKILLS_MODAL_OPEN")

            skills_section = skills_heading.locator("xpath=ancestor::*[.//button[contains(., 'Save')]][1]").first
            if skills_section.count() == 0:
                skills_section = aiesec_page.locator("main")

            for idx, skill_name in enumerate(skills_list):
                level_name = levels_list[idx] if idx < len(levels_list) else (levels_list[-1] if levels_list else "Beginner")
                if idx > 0:
                    add_btn = skills_section.locator("button:has-text('Add skill'), button:has-text('Add Skill')").locator("visible=true").first
                    add_btn.click()
                    time.sleep(0.8)

                selects = skills_section.locator("div.ant-select").locator("visible=true")
                if selects.count() < 2:
                    raise RuntimeError("SKILLS_DROPDOWNS_NOT_VISIBLE")
                select_verified_ant_dropdown(selects.nth(-2), skill_name, f"Skill #{idx + 1}")
                select_verified_ant_dropdown(selects.nth(-1), level_name, f"Level #{idx + 1}")

            skills_section.locator("button:has-text('Save')").locator("visible=true").last.click()
            time.sleep(2.5)

            body_after_skills = aiesec_page.locator("main").inner_text()
            for skill_name in skills_list:
                if norm(skill_name) not in norm(body_after_skills):
                    raise RuntimeError(f"PROFILE_SKILLS_NOT_VERIFIED: {skill_name}")

        return temp_email

    except Exception:
        try:
            aiesec_page.screenshot(path="failure_debug.png", full_page=True)
            print("   -> Screenshot kegagalan disimpan ke failure_debug.png", flush=True)
        except Exception:
            pass
        raise
    finally:
        aiesec_page.close()


def main():
    sheet = connect_sheet()
    all_values = sheet.get_all_values()

    if len(all_values) < 4:
        print("Tidak ada data mulai baris 4.", flush=True)
        return

    processed_count = 0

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

        for idx in range(3, len(all_values)):
            if MAX_ROWS_PER_RUN and processed_count >= MAX_ROWS_PER_RUN:
                print(f"Batas uji coba {MAX_ROWS_PER_RUN} baris tercapai.", flush=True)
                break

            row_num = idx + 1
            row = all_values[idx]
            row += [""] * (16 - len(row))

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

            if not first_name or status_j == "TRUE":
                continue

            processed_count += 1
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
                created_email = process_row(context, smail_page, row_data)
                commit_sheet_success(sheet, row_num, created_email)
                print(f"[Row {row_num}] SUKSES TERVERIFIKASI! J{row_num}=TRUE, O{row_num}={created_email}", flush=True)
                create_new_smailpro_email(smail_page)

            except Exception as e:
                err_msg = str(e)
                print(f"[Row {row_num}] GAGAL: {err_msg}", flush=True)
                commit_sheet_failure(sheet, row_num, err_msg)
                try:
                    context.clear_cookies()
                    create_new_smailpro_email(smail_page)
                except Exception:
                    pass

        browser.close()


if __name__ == "__main__":
    main()
