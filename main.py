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
TARGET_LOCAL_OFFICE = "Universitas Diponegoro"  # Dikunci langsung ke Universitas Diponegoro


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


def select_custom_dropdown(container, option_text: str, exact_prefer: bool = False) -> bool:
    """Memilih opsi pada custom dropdown atau native select. Mengembalikan True jika opsi cocok ditemukan."""
    option_text = option_text.strip()
    if not option_text:
        return False

    page = container.page
    container.scroll_into_view_if_needed()
    time.sleep(0.2)

    native_select = container.locator("select").first
    if native_select.count() > 0:
        try:
            matched_val = native_select.evaluate(
                """(sel, target) => {
                    const lower = target.toLowerCase().trim();
                    let opt = Array.from(sel.options).find(o => (o.text || '').trim().toLowerCase() === lower);
                    if (!opt) {
                        opt = Array.from(sel.options).find(o => (o.text || '').toLowerCase().includes(lower));
                    }
                    if (!opt) return null;
                    sel.value = opt.value;
                    sel.dispatchEvent(new Event('input', { bubbles: true }));
                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                    if (window.jQuery) {
                        window.jQuery(sel).val(opt.value).trigger('change');
                    }
                    return opt.value;
                }""",
                option_text
            )
            if matched_val:
                time.sleep(0.5)
                return True
        except Exception:
            pass

    clickable = container.locator(".ant-select-selector").first
    if clickable.count() == 0:
        clickable = container

    try:
        clickable.click(timeout=6000)
    except Exception:
        clickable.click(force=True)
    time.sleep(0.7)

    search_input = page.locator(
        ".ant-select-dropdown:visible input, "
        "[role='listbox']:visible input, "
        "input[type='search']:visible"
    ).first
    if search_input.count() > 0:
        try:
            search_input.fill("")
            search_input.type(option_text, delay=50)
        except Exception:
            page.keyboard.type(option_text, delay=50)
    else:
        try:
            page.keyboard.type(option_text, delay=50)
        except Exception:
            pass

    time.sleep(1.0)

    candidates = page.locator(
        ".ant-select-dropdown:visible .ant-select-item-option, "
        "[role='option']:visible, "
        ".select2-results__option:visible, "
        "li:visible"
    )

    chosen = None
    count = candidates.count()
    lower_target = option_text.lower()

    for i in range(count):
        item = candidates.nth(i)
        try:
            txt = (item.inner_text() or "").strip()
        except Exception:
            continue
        if not txt:
            continue
        if exact_prefer and txt.lower() == lower_target:
            chosen = item
            break
        if lower_target in txt.lower():
            chosen = item
            if not exact_prefer:
                break

    if chosen is not None:
        try:
            chosen.scroll_into_view_if_needed()
            chosen.click(timeout=5000)
        except Exception:
            chosen.click(force=True)
        time.sleep(0.6)
        return True

    page.keyboard.press("Escape")
    time.sleep(0.4)
    return False


def set_select2_by_text(page, select_id: str, target_text: str) -> str | None:
    """Memilih opsi pada <select> Select2 berdasarkan teks opsi, memicu event change, dan mengembalikan teks terpilih."""
    target_text = target_text.strip()
    if not target_text:
        return None

    # Tunggu opsi Select2 terisi (khususnya lc_dropdown yang dimuat setelah country dipilih)
    try:
        page.wait_for_function(
            """(id) => {
                const el = document.getElementById(id);
                return el && el.options && el.options.length > 1;
            }""",
            arg=select_id,
            timeout=12000,
        )
    except Exception:
        pass

    matched_text = page.evaluate("""({ selectId, targetText }) => {
        const sel = document.getElementById(selectId);
        if (!sel) return null;
        const lower = targetText.toLowerCase();
        let opt = Array.from(sel.options).find(o => (o.text || '').trim().toLowerCase() === lower);
        if (!opt) {
            opt = Array.from(sel.options).find(o => (o.text || '').toLowerCase().includes(lower));
        }
        if (!opt) return null;
        sel.value = opt.value;
        sel.dispatchEvent(new Event('input', { bubbles: true }));
        sel.dispatchEvent(new Event('change', { bubbles: true }));
        if (window.jQuery) {
            window.jQuery(sel).val(opt.value).trigger('change');
        }
        return (opt.text || '').trim();
    }""", {"selectId": select_id, "targetText": target_text})

    if matched_text:
        time.sleep(1.0)
        return matched_text

    select2_box = page.locator(f"#select2-{select_id}-container").first
    if select2_box.count() > 0:
        select2_box.scroll_into_view_if_needed()
        select2_box.click(force=True)
        time.sleep(0.6)
        search_box = page.locator(".select2-search__field:visible").first
        if search_box.count() > 0:
            search_box.fill(target_text)
            time.sleep(0.8)
            opt_row = page.locator(".select2-results__option:visible").filter(
                has_text=re.compile(re.escape(target_text), re.I)
            ).first
            if opt_row.count() > 0:
                chosen_label = (opt_row.inner_text() or "").strip()
                opt_row.click(force=True)
                time.sleep(0.8)
                return chosen_label
            page.keyboard.press("Escape")
            time.sleep(0.4)
    return None


def select_referral_field(page, referral_text: str):
    """Memilih Referral secara spesifik pada halaman sign-up tanpa memilih opsi acak."""
    referral_text = referral_text.strip()
    if not referral_text:
        return

    ref_select = page.locator("select[name*='referral' i], select[id*='referral' i]").first
    if ref_select.count() > 0:
        parent_box = ref_select.locator("..")
        if select_custom_dropdown(parent_box, referral_text):
            print(f"   -> Referral dipilih: {referral_text}", flush=True)
            return

    ref_label = page.get_by_text(re.compile(r"Referral|Where did you first hear", re.I)).first
    if ref_label.count() > 0:
        ref_block = ref_label.locator("xpath=ancestor::*[self::div or self::section or self::form][1]")
        ref_control = ref_block.locator("div.ant-select, [class*='select'], button[role='combobox'], select").locator("visible=true").first
        if ref_control.count() > 0 and select_custom_dropdown(ref_control, referral_text):
            print(f"   -> Referral dipilih: {referral_text}", flush=True)
            return

    print(f"   -> Referral '{referral_text}' tidak cocok/ditemukan di form sign-up", flush=True)


def get_smailpro_email(page) -> str:
    if "smailpro.com" not in page.url:
        page.goto("https://smailpro.com/", wait_until="domcontentloaded")
        time.sleep(3)

    for _ in range(25):
        email_inputs = page.locator("input")
        for i in range(email_inputs.count()):
            try:
                val = (email_inputs.nth(i).input_value() or "").strip()
                if "@" in val and "." in val.split("@")[-1]:
                    return val
            except Exception:
                continue

        try:
            body_text = page.locator("body").inner_text()
            for candidate in re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", body_text):
                low = candidate.lower()
                if not any(skip in low for skip in ("smailpro", "no-reply", "noreply", "example.com", "support@")):
                    return candidate
        except Exception:
            pass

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


def process_row(context, smail_page, row_data: dict) -> str:
    aiesec_page = context.new_page()
    try:
        # 1. Ambil email temporary
        temp_email = get_smailpro_email(smail_page)
        print(f"   -> Menggunakan email: {temp_email}", flush=True)

        # 2. Langsung ke halaman login/signup AIESEC & hindari redirect Google OAuth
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

        # 3. Tunggu halaman "Confirm your email" / 6 kotak OTP muncul
        aiesec_page.get_by_text("Confirm your email", exact=False).or_(
            aiesec_page.locator("input[maxlength='1']").first
        ).first.wait_for(state="visible", timeout=20000)

        # 4. Ambil OTP dari SmailPro
        otp_code = fetch_otp_from_smailpro(smail_page)
        print(f"   -> OTP ditemukan: {otp_code}", flush=True)

        # 5. Masukkan OTP ke 6 kotak input & klik Verify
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

        # 6. Halaman Create your AIESEC account
        aiesec_page.locator("text=/Create your AIESEC account/i").wait_for(state="visible", timeout=20000)
        time.sleep(1)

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

        chosen_country = set_select2_by_text(aiesec_page, "country", "Indonesia")
        if not chosen_country:
            raise RuntimeError("Gagal memilih Country 'Indonesia'.")
        print(f"   -> Country dipilih: {chosen_country}", flush=True)
        time.sleep(1.2)

        # Kunci Local Office langsung ke Universitas Diponegoro
        chosen_lc = set_select2_by_text(aiesec_page, "lc_dropdown", TARGET_LOCAL_OFFICE)
        if not chosen_lc:
            raise RuntimeError(f"Local Office '{TARGET_LOCAL_OFFICE}' tidak ditemukan di dropdown.")
        print(f"   -> Local Office dipilih: {chosen_lc}", flush=True)
        time.sleep(0.6)

        if row_data["referral"]:
            select_referral_field(aiesec_page, row_data["referral"])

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

        # 7. Edit Profile Details
        aiesec_page.goto("https://aiesec.org/profile/edit", wait_until="domcontentloaded")
        time.sleep(4)
        dismiss_popups(aiesec_page)
        print(f"   -> Buka /profile/edit (URL: {aiesec_page.url})", flush=True)

        if "aiesec.org/profile/edit" in aiesec_page.url:
            pencil_btns = aiesec_page.locator("main button.ant-btn-link.p-0").locator("visible=true")
            if pencil_btns.count() > 0:
                try:
                    pencil_btns.nth(0).scroll_into_view_if_needed()
                    pencil_btns.nth(0).click(timeout=5000)
                    time.sleep(1.5)
                    print("   -> Klik pensil Profile Details", flush=True)
                except Exception as e:
                    print(f"   -> Gagal klik pensil profil: {e}", flush=True)

            if row_data["gender"]:
                gender_lbl = aiesec_page.get_by_text(re.compile(r"^\s*Gender\s*$", re.I)).first
                if gender_lbl.count() > 0:
                    g_block = gender_lbl.locator("xpath=ancestor::*[self::div or self::section][.//*[contains(@class,'ant-select') or self::select]][1]")
                    g_ctrl = g_block.locator("div.ant-select, select").locator("visible=true").first
                    if g_ctrl.count() > 0 and select_custom_dropdown(g_ctrl, row_data["gender"], exact_prefer=True):
                        print(f"   -> Gender dipilih: {row_data['gender']}", flush=True)
                    else:
                        print(f"   -> Gender '{row_data['gender']}' belum terpilih", flush=True)

            if row_data["dob"]:
                dob_formatted = normalize_dob(row_data["dob"])
                dob_input = aiesec_page.locator(
                    ".ant-picker-input input, input[placeholder*='Birth' i], input[placeholder*='date' i], input[type='date']"
                ).locator("visible=true").first
                if dob_input.count() > 0:
                    dob_input.click(force=True)
                    time.sleep(0.3)
                    dob_input.fill(dob_formatted)
                    time.sleep(0.4)
                    aiesec_page.keyboard.press("Enter")
                    time.sleep(0.4)
                    print(f"   -> DOB diisi: {dob_formatted}", flush=True)
                else:
                    print(f"   -> DOB input tidak ditemukan (nilai: {dob_formatted})", flush=True)

            nat_lbl = aiesec_page.get_by_text(re.compile(r"Nationality", re.I)).first
            if nat_lbl.count() > 0:
                n_block = nat_lbl.locator("xpath=ancestor::*[self::div or self::section][.//*[contains(@class,'ant-select') or self::select]][1]")
                n_ctrl = n_block.locator("div.ant-select, select").locator("visible=true").first
                if n_ctrl.count() > 0 and select_custom_dropdown(n_ctrl, "Indonesia"):
                    print("   -> Nationality dipilih: Indonesia", flush=True)
                else:
                    print("   -> Nationality 'Indonesia' belum terpilih", flush=True)

            save_profile_btn = aiesec_page.locator("button:has-text('Save')").locator("visible=true").first
            if save_profile_btn.count() > 0:
                save_profile_btn.scroll_into_view_if_needed()
                save_profile_btn.click(force=True)
                time.sleep(2.5)
                print("   -> Klik Save profil", flush=True)

            # 8. Edit Skills
            skills_list = [s.strip() for s in row_data["skills"].split(",") if s.strip()]
            levels_list = [l.strip() for l in row_data["levels"].split(",") if l.strip()]

            if skills_list:
                skills_heading = aiesec_page.locator("main h1, main h2, main h3, main h4, main div, main span").filter(
                    has_text=re.compile(r"^\s*Skills\s*$", re.I)
                ).first
                skills_opened = False
                if skills_heading.count() > 0:
                    skills_header = skills_heading.locator("xpath=ancestor::*[.//*[self::button or self::svg]][1]").first
                    skills_pencil = skills_header.locator("button.ant-btn-link.p-0, button:has(svg)").locator("visible=true").first
                    if skills_pencil.count() > 0:
                        try:
                            skills_pencil.scroll_into_view_if_needed()
                            skills_pencil.click(force=True)
                            time.sleep(1.5)
                            skills_opened = True
                            print("   -> Klik pensil Skills", flush=True)
                        except Exception as e:
                            print(f"   -> Gagal klik pensil Skills: {e}", flush=True)

                if not skills_opened and pencil_btns.count() > 1:
                    try:
                        pencil_btns.nth(1).scroll_into_view_if_needed()
                        pencil_btns.nth(1).click(force=True)
                        time.sleep(1.5)
                        skills_opened = True
                        print("   -> Klik pensil alternatif Skills", flush=True)
                    except Exception:
                        pass

                saved_any_skill = False
                for idx, skill_name in enumerate(skills_list):
                    level_name = levels_list[idx] if idx < len(levels_list) else (levels_list[-1] if levels_list else "Beginner")

                    add_skill_btn = aiesec_page.locator("button:has-text('Add skill'), button:has-text('Add Skill'), a:has-text('Add skill')").locator("visible=true").first
                    if add_skill_btn.count() > 0 and idx > 0:
                        add_skill_btn.click(force=True)
                        time.sleep(0.8)

                    visible_selects = aiesec_page.locator("main div.ant-select").locator("visible=true")
                    if visible_selects.count() >= 2:
                        ok_skill = select_custom_dropdown(visible_selects.nth(-2), skill_name)
                        ok_level = select_custom_dropdown(visible_selects.nth(-1), level_name)
                        if ok_skill or ok_level:
                            saved_any_skill = True
                            print(f"   -> Skill diproses: {skill_name} ({level_name})", flush=True)
                        else:
                            print(f"   -> Opsi skill '{skill_name}' tidak ditemukan", flush=True)
                    else:
                        print(f"   -> Dropdown skill/level belum terbuka untuk '{skill_name}'", flush=True)

                if saved_any_skill:
                    save_skills_btn = aiesec_page.locator("button:has-text('Save')").locator("visible=true").last
                    if save_skills_btn.count() > 0:
                        save_skills_btn.scroll_into_view_if_needed()
                        save_skills_btn.click(force=True)
                        time.sleep(2.5)
                        print(f"   -> Klik Save skills ({skills_list})", flush=True)

        # 9. Log out
        menu_btn = aiesec_page.locator("header button, nav button").locator("visible=true").last
        if menu_btn.count() > 0:
            menu_btn.click(timeout=5000)
            time.sleep(1)
            logout_btn = aiesec_page.get_by_text("Log out", exact=False).locator("visible=true").first
            if logout_btn.count() > 0:
                logout_btn.click(timeout=5000)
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

            print(f"\n[Row {row_num}] Memproses: {first_name} {last_name} (LC: {TARGET_LOCAL_OFFICE})...", flush=True)
            row_data = {
                "first_name": first_name,
                "last_name": last_name,
                "password": password,
                "phone": phone,
                "local_office": TARGET_LOCAL_OFFICE,
                "referral": referral,
                "dob": dob,
                "gender": gender,
                "skills": skills,
                "levels": levels,
            }

            try:
                created_email = process_row(context, smail_page, row_data)

                sheet.update_acell(f"J{row_num}", "TRUE")
                sheet.update_acell(f"O{row_num}", created_email)
                print(f"[Row {row_num}] SUKSES! J{row_num}=TRUE, O{row_num}={created_email}", flush=True)

                create_new_smailpro_email(smail_page)

            except Exception as e:
                print(f"[Row {row_num}] GAGAL: {e}", flush=True)
                try:
                    context.clear_cookies()
                    create_new_smailpro_email(smail_page)
                except Exception as sm_err:
                    print(f"   -> Gagal buat email SmailPro baru: {sm_err}", flush=True)

        browser.close()


if __name__ == "__main__":
    main()
