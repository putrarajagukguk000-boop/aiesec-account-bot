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
                close_btn.click(force=True)
                time.sleep(0.5)
    except Exception:
        pass


def select_verified_select2(page, select_id: str, target_text: str, field_name: str):
    """Membuka Select2 secara visual, mengetik teks, mengklik opsi eksak, dan memverifikasi teks terpilih."""
    target_text = target_text.strip()
    if not target_text:
        return

    container = page.locator(f"#select2-{select_id}-container").first
    if container.count() == 0:
        # Fallback jika Select2 tidak terpasang dan memakai <select> standar
        sel = page.locator(f"#{select_id}").first
        if sel.count() > 0:
            sel.select_option(label=target_text)
            time.sleep(0.5)
            return
        raise RuntimeError(f"Kontrol {field_name} (#{select_id}) tidak ditemukan.")

    container.scroll_into_view_if_needed()
    container.click()
    time.sleep(0.6)

    search_field = page.locator(".select2-container--open .select2-search__field").first
    if search_field.count() > 0:
        search_field.fill("")
        search_field.type(target_text, delay=40)
        time.sleep(1.0)

    options = page.locator(".select2-results__option:not(.select2-results__message)")
    matched = False
    lower_target = target_text.lower()

    # Prioritaskan pencocokan teks eksak terlebih dahulu
    for i in range(options.count()):
        opt = options.nth(i)
        txt = (opt.inner_text() or "").strip()
        if txt.lower() == lower_target:
            opt.click()
            matched = True
            break

    # Jika tidak ada yang persis sama, cari yang mengandung teks tersebut
    if not matched:
        for i in range(options.count()):
            opt = options.nth(i)
            txt = (opt.inner_text() or "").strip()
            if lower_target in txt.lower():
                opt.click()
                matched = True
                break

    if not matched:
        page.keyboard.press("Escape")
        raise RuntimeError(f"Opsi '{target_text}' tidak ditemukan pada dropdown {field_name}.")

    time.sleep(0.8)
    selected_display = (container.inner_text() or "").strip()
    if lower_target not in selected_display.lower():
        raise RuntimeError(f"Verifikasi gagal untuk {field_name}: diharapkan '{target_text}', terbaca '{selected_display}'.")

    print(f"   -> {field_name} terverifikasi: {selected_display}", flush=True)


def select_verified_ant_dropdown(container, target_text: str, field_name: str):
    """Memilih opsi pada Ant Design Select secara interaktif dan memverifikasi nilai terpilih."""
    target_text = target_text.strip()
    if not target_text:
        return

    page = container.page
    selector = container.locator(".ant-select-selector").first
    if selector.count() == 0:
        selector = container

    selector.scroll_into_view_if_needed()
    selector.click()
    time.sleep(0.6)

    search_input = selector.locator("input").first
    if search_input.count() > 0:
        try:
            search_input.fill("")
            search_input.type(target_text, delay=40)
            time.sleep(0.9)
        except Exception:
            pass

    options = page.locator(".ant-select-dropdown:visible .ant-select-item-option")
    matched = False
    lower_target = target_text.lower()

    for i in range(options.count()):
        opt = options.nth(i)
        txt = (opt.inner_text() or "").strip()
        if txt.lower() == lower_target:
            opt.click()
            matched = True
            break

    if not matched:
        for i in range(options.count()):
            opt = options.nth(i)
            txt = (opt.inner_text() or "").strip()
            if lower_target in txt.lower():
                opt.click()
                matched = True
                break

    if not matched:
        page.keyboard.press("Escape")
        raise RuntimeError(f"Opsi '{target_text}' tidak ditemukan pada Ant Design dropdown {field_name}.")

    time.sleep(0.6)
    selected_item = container.locator(".ant-select-selection-item").first
    selected_text = (selected_item.inner_text() if selected_item.count() > 0 else container.inner_text() or "").strip()

    if lower_target not in selected_text.lower():
        raise RuntimeError(f"Verifikasi gagal untuk {field_name}: diharapkan '{target_text}', terbaca '{selected_text}'.")

    print(f"   -> {field_name} terverifikasi: {selected_text}", flush=True)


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
    page.goto("https://smailpro.com/", wait_until="domcontentloaded")
    time.sleep(2.5)

    plus_btn = page.locator("button[title='Create temporary email'], button.bg-green-700, button.bg-green-500").first
    if plus_btn.count() == 0:
        plus_btn = page.locator("input[value*='@'] ~ button").last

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


def process_row(context, smail_page, row_data: dict) -> str:
    aiesec_page = context.new_page()
    try:
        temp_email = get_smailpro_email(smail_page)
        print(f"   -> Menggunakan email: {temp_email}", flush=True)

        # 1. Login / Mulai Sign-Up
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
                candidate_email.wait_for(state="visible", timeout=12000)
                email_field = candidate_email
                break
            except Exception:
                if attempt == 2:
                    raise RuntimeError("Form input email di auth.aiesec.org tidak muncul.")
                aiesec_page.reload(wait_until="domcontentloaded")
                time.sleep(2)

        email_field.fill(temp_email)
        time.sleep(0.3)

        continue_btn = aiesec_page.locator("button:has-text('Continue'):not(:has-text('Google'))").first
        continue_btn.click()
        time.sleep(2.5)

        if "accounts.google.com" in aiesec_page.url:
            raise RuntimeError("Ter-redirect ke Google Sign-in, bukan verifikasi OTP.")

        # 2. Verifikasi OTP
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

        time.sleep(0.5)
        aiesec_page.locator("button:has-text('Verify')").first.click()

        # 3. Form Create Account
        aiesec_page.locator("text=/Create your AIESEC account/i").wait_for(state="visible", timeout=20000)
        time.sleep(1)

        aiesec_page.locator("input[placeholder*='First Name' i], input[name*='first' i]").first.fill(row_data["first_name"])
        aiesec_page.locator("input[placeholder*='Last Name' i], input[name*='last' i]").first.fill(row_data["last_name"])
        aiesec_page.locator("input[type='password'], input[placeholder*='Password' i], input[name*='password' i]").first.fill(row_data["password"])

        phone_input = aiesec_page.locator("input[placeholder*='Phone' i], input[type='tel'], input[name*='phone' i]").first
        phone_input.fill(row_data["phone"])

        select_verified_select2(aiesec_page, "country", "Indonesia", "Country")
        time.sleep(1.2)  # Beri waktu AJAX memuat daftar Local Office setelah Country dipilih

        if row_data["local_office"]:
            select_verified_select2(aiesec_page, "lc_dropdown", row_data["local_office"], "Local Office")

        if row_data["referral"]:
            # Cari ID select referral secara dinamis jika berbeda dari #referral
            ref_select_id = aiesec_page.evaluate("""() => {
                const s = Array.from(document.querySelectorAll('select')).find(el =>
                    ((el.id || '') + ' ' + (el.name || '')).toLowerCase().includes('referral')
                );
                return s ? s.id : null;
            }""")
            if ref_select_id:
                select_verified_select2(aiesec_page, ref_select_id, row_data["referral"], "Referral")
            else:
                ref_block = aiesec_page.get_by_text(re.compile(r"Referral|Where did you first hear", re.I)).first.locator("xpath=ancestor::*[self::div or self::section][1]")
                ref_ant = ref_block.locator("div.ant-select").first
                if ref_ant.count() > 0:
                    select_verified_ant_dropdown(ref_ant, row_data["referral"], "Referral")
                else:
                    raise RuntimeError("Kontrol dropdown Referral tidak ditemukan di halaman sign-up.")

        terms_cb = aiesec_page.locator("#terms").first
        if terms_cb.count() == 0:
            terms_cb = aiesec_page.locator("input[type='checkbox']").last
        terms_cb.scroll_into_view_if_needed()
        if not terms_cb.is_checked():
            terms_cb.check(force=True)

        finish_btn = aiesec_page.locator("button[type='submit'], input[type='submit'], button").filter(
            has_text=re.compile(r"finish\s*sign.?up", re.I)
        ).first
        finish_btn.scroll_into_view_if_needed()
        finish_btn.click()

        # Tunggu benar-benar keluar dari domain auth.aiesec.org
        redirected = False
        for _ in range(25):
            time.sleep(1)
            cur_url = aiesec_page.url
            if "aiesec.org" in cur_url and "auth.aiesec.org" not in cur_url and "/auth" not in cur_url:
                redirected = True
                break

        if not redirected:
            raise RuntimeError(f"Gagal keluar dari halaman auth setelah Finish Sign-up (URL terakhir: {aiesec_page.url}).")

        time.sleep(2)

        # 4. Buka & Edit Profile Details di /profile/edit
        aiesec_page.goto("https://aiesec.org/profile/edit", wait_until="networkidle")
        time.sleep(2)
        dismiss_popups(aiesec_page)

        if "auth.aiesec.org" in aiesec_page.url or "aiesec.org/profile/edit" not in aiesec_page.url:
            raise RuntimeError(f"Sesi tidak valid saat membuka /profile/edit (URL: {aiesec_page.url}).")

        print(f"   -> Halaman profil terbuka: {aiesec_page.url}", flush=True)

        # Isolasi section berdasarkan heading 'Profile Details'
        profile_heading = aiesec_page.locator("main h1, main h2, main h3, main h4, main div, main span").filter(
            has_text=re.compile(r"^\s*Profile Details\s*$", re.I)
        ).first
        if profile_heading.count() == 0:
            raise RuntimeError("Heading 'Profile Details' tidak ditemukan di /profile/edit.")

        profile_card = profile_heading.locator("xpath=ancestor::*[.//*[local-name()='svg']][2]").first
        profile_edit_btn = profile_card.locator("button:has(svg)").locator("visible=true").first
        if profile_edit_btn.count() == 0:
            raise RuntimeError("Tombol edit pada section 'Profile Details' tidak ditemukan.")

        profile_edit_btn.scroll_into_view_if_needed()
        profile_edit_btn.click()
        time.sleep(1.5)
        print("   -> Mode edit Profile Details terbuka", flush=True)

        # Isi Gender
        if row_data["gender"]:
            gender_lbl = aiesec_page.locator("main label, main span, main div").filter(
                has_text=re.compile(r"^\s*Gender\s*$", re.I)
            ).first
            gender_form_item = gender_lbl.locator("xpath=ancestor::*[contains(@class,'ant-form-item') or .//*[contains(@class,'ant-select')]][1]").first
            gender_select = gender_form_item.locator("div.ant-select").first
            if gender_select.count() == 0:
                raise RuntimeError("Dropdown Ant Design untuk Gender tidak ditemukan.")
            select_verified_ant_dropdown(gender_select, row_data["gender"], "Gender")

        # Isi Date of Birth
        if row_data["dob"]:
            dob_formatted = normalize_dob(row_data["dob"])
            dob_lbl = aiesec_page.locator("main label, main span, main div").filter(
                has_text=re.compile(r"Date of Birth|Birth", re.I)
            ).first
            dob_form_item = dob_lbl.locator("xpath=ancestor::*[contains(@class,'ant-form-item') or .//input][1]").first
            dob_input = dob_form_item.locator("input").first
            if dob_input.count() == 0:
                raise RuntimeError("Input Date of Birth tidak ditemukan.")

            dob_input.click(force=True)
            time.sleep(0.3)
            dob_input.fill("")
            dob_input.type(dob_formatted, delay=40)
            time.sleep(0.4)
            aiesec_page.keyboard.press("Enter")
            time.sleep(0.4)

            actual_dob = dob_input.input_value().strip()
            if not actual_dob:
                raise RuntimeError(f"Verifikasi DOB gagal: input tetap kosong setelah diisi '{dob_formatted}'.")
            print(f"   -> DOB terverifikasi: {actual_dob}", flush=True)

        # Isi Nationality -> Indonesia
        nat_lbl = aiesec_page.locator("main label, main span, main div").filter(
            has_text=re.compile(r"^\s*Nationality\s*$", re.I)
        ).first
        nat_form_item = nat_lbl.locator("xpath=ancestor::*[contains(@class,'ant-form-item') or .//*[contains(@class,'ant-select')]][1]").first
        nat_select = nat_form_item.locator("div.ant-select").first
        if nat_select.count() == 0:
            raise RuntimeError("Dropdown Ant Design untuk Nationality tidak ditemukan.")
        select_verified_ant_dropdown(nat_select, "Indonesia", "Nationality")

        # Klik Save di dalam form Profile Details
        save_profile_btn = aiesec_page.locator("main button:has-text('Save')").locator("visible=true").first
        if save_profile_btn.count() == 0:
            raise RuntimeError("Tombol Save untuk Profile Details tidak ditemukan.")
        save_profile_btn.scroll_into_view_if_needed()
        save_profile_btn.click()
        time.sleep(2.5)
        print("   -> Profile Details disimpan", flush=True)

        # 5. Isolasi Section & Edit Skills
        skills_list = [s.strip() for s in row_data["skills"].split(",") if s.strip()]
        levels_list = [l.strip() for l in row_data["levels"].split(",") if l.strip()]

        if skills_list:
            skills_heading = aiesec_page.locator("main h1, main h2, main h3, main h4, main div, main span").filter(
                has_text=re.compile(r"^\s*Skills\s*$", re.I)
            ).first
            if skills_heading.count() == 0:
                raise RuntimeError("Heading 'Skills' tidak ditemukan di /profile/edit.")

            skills_card = skills_heading.locator("xpath=ancestor::*[.//*[local-name()='svg']][2]").first
            skills_edit_btn = skills_card.locator("button:has(svg)").locator("visible=true").first
            if skills_edit_btn.count() == 0:
                raise RuntimeError("Tombol edit pada section 'Skills' tidak ditemukan.")

            skills_edit_btn.scroll_into_view_if_needed()
            skills_edit_btn.click()
            time.sleep(1.5)
            print("   -> Mode edit Skills terbuka", flush=True)

            # Re-query container section Skills setelah masuk mode edit
            skills_active_section = skills_heading.locator("xpath=ancestor::*[.//button[contains(., 'Save')]][1]").first
            if skills_active_section.count() == 0:
                skills_active_section = aiesec_page.locator("main")

            for idx, skill_name in enumerate(skills_list):
                level_name = levels_list[idx] if idx < len(levels_list) else (levels_list[-1] if levels_list else "Beginner")

                if idx > 0:
                    add_skill_btn = skills_active_section.locator("button:has-text('Add skill'), button:has-text('Add Skill'), a:has-text('Add skill')").locator("visible=true").first
                    if add_skill_btn.count() == 0:
                        raise RuntimeError(f"Tombol 'Add skill' di dalam section Skills tidak ditemukan untuk skill ke-{idx + 1} ('{skill_name}').")
                    add_skill_btn.scroll_into_view_if_needed()
                    add_skill_btn.click()
                    time.sleep(0.8)

                section_selects = skills_active_section.locator("div.ant-select").locator("visible=true")
                if section_selects.count() < 2:
                    raise RuntimeError(f"Dropdown Skill & Level tidak muncul di dalam section Skills (ditemukan {section_selects.count()} dropdown).")

                select_verified_ant_dropdown(section_selects.nth(-2), skill_name, f"Skill #{idx + 1}")
                select_verified_ant_dropdown(section_selects.nth(-1), level_name, f"Level #{idx + 1}")

            save_skills_btn = skills_active_section.locator("button:has-text('Save')").locator("visible=true").last
            if save_skills_btn.count() == 0:
                raise RuntimeError("Tombol Save di dalam section Skills tidak ditemukan.")
            save_skills_btn.scroll_into_view_if_needed()
            save_skills_btn.click()
            time.sleep(2.5)
            print(f"   -> Skills tersimpan & terverifikasi: {skills_list}", flush=True)

        # 6. Log out bersih
        menu_btn = aiesec_page.locator("header button, nav button").locator("visible=true").last
        if menu_btn.count() > 0:
            menu_btn.click()
            time.sleep(1)
            logout_btn = aiesec_page.get_by_text("Log out", exact=False).locator("visible=true").first
            if logout_btn.count() > 0:
                logout_btn.click()
                time.sleep(2)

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
                created_email = process_row(context, smail_page, row_data)

                # Status TRUE hanya ditulis setelah seluruh verifikasi sign-up, profil, dan skills lolos
                sheet.update_acell(f"J{row_num}", "TRUE")
                sheet.update_acell(f"O{row_num}", created_email)
                print(f"[Row {row_num}] SUKSES TERVERIFIKASI! J{row_num}=TRUE, O{row_num}={created_email}", flush=True)

                create_new_smailpro_email(smail_page)

            except Exception as e:
                print(f"[Row {row_num}] GAGAL & DIHENTIKAN: {e}", flush=True)
                print("   -> Kolom J tidak diubah ke TRUE. Periksa pesan error di atas untuk penyesuaian selector.", flush=True)
                break

        browser.close()


if __name__ == "__main__":
    main()
