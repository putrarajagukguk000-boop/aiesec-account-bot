# main.py
"""
Automation: AIESEC sign-up + profile edit + Google Sheets update.
Jalankan di GitHub Actions dengan:
xvfb-run --auto-servernum --server-args="-screen 0 1366x768x24" python main.py
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import gspread
from dateutil import parser as date_parser
from google.oauth2.service_account import Credentials
from playwright.sync_api import (
    Page,
    BrowserContext,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)
from smailpro_api import SmailProAPI, Provider

# ---------------------------------------------------------------------------
# Konfigurasi
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger("aiesec-automation")

SHEET_ID = os.environ["GOOGLE_SHEET_ID"]
SHEET_NAME = "Central Data"
START_ROW = 4

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

AUTH_LOGIN_URL = "https://auth.aiesec.org/users/sign_in#login"
AIESEC_HOME = "https://aiesec.org"
PROFILE_EDIT_URL = "https://aiesec.org/profile/edit"

DEFAULT_TIMEOUT = 30_000  # ms; naikkan dari 15_000
NAV_TIMEOUT = 60_000


# ---------------------------------------------------------------------------
# Google Sheets helper
# ---------------------------------------------------------------------------

class SheetRepo:
    """Akses terpusat ke sheet Central Data."""

    def __init__(self) -> None:
        creds = Credentials.from_service_account_file(
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"], scopes=SCOPES
        )
        self.gc = gspread.authorize(creds)
        self.ws = self.gc.open_by_key(SHEET_ID).worksheet(SHEET_NAME)

    def get_row(self, row: int) -> list[str]:
        values = self.ws.row_values(row)
        # pastikan panjang minimal 15 kolom
        return values + [""] * (15 - len(values))

    def update_cell(self, row: int, col: int, value: str) -> None:
        self.ws.update_cell(row, col, value)

    def mark_success(self, row: int, email: str) -> None:
        self.update_cell(row, 10, "TRUE")   # J
        self.update_cell(row, 15, email)    # O


# ---------------------------------------------------------------------------
# SmailPro (API-first, bebas iklan)
# ---------------------------------------------------------------------------

class SmailProInbox:
    """
    Menggunakan smailpro-api untuk menghindari overlay iklan.
    Jika solver CAPTCHA tidak tersedia, fallback ke UI dapat diaktifkan
    lewat env S MAILPRO_UI_FALLBACK=1.
    """

    def __init__(self) -> None:
        self.api = SmailProAPI(
            provider=Provider.GOOGLE,
            solver_url=os.environ.get("SMAILPRO_SOLVER_URL", "http://127.0.0.1:8000"),
        )
        self.email_info: Optional[dict] = None

    def create_email(self) -> str:
        self.email_info = self.api.create_email()
        address = self.email_info["address"]
        logger.info("SmailPro email dibuat: %s", address)
        return address

    def wait_for_otp(
        self, subject_contains: str = "is your OTP for AIESEC Auth", timeout_s: int = 120
    ) -> str:
        assert self.email_info, "create_email() harus dipanggil lebih dulu"
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            inbox = self.api.fetch_inbox(self.email_info)
            for msg in inbox.get("messages", []):
                if subject_contains.lower() in (msg.get("subject") or "").lower():
                    detail = self.api.fetch_message(self.email_info, msg["mid"])
                    body = detail.get("body") or ""
                    otp = extract_otp(body)
                    if otp:
                        logger.info("OTP ditemukan: %s", otp)
                        return otp
            time.sleep(3)
        raise TimeoutError(f"OTP tidak ditemukan dalam {timeout_s}s")


def extract_otp(text: str) -> Optional[str]:
    match = re.search(r"\b(\d{6})\b", text)
    return match.group(1) if match else None


# ---------------------------------------------------------------------------
# Playwright helpers: Ant Design & overlay
# ---------------------------------------------------------------------------

def dismiss_ads(page: Page) -> None:
    """Tutup overlay iklan SmailPro jika UI fallback digunakan."""
    selectors = [
        "iframe[id*='google_ads_iframe']",
        "div[class*='interstitial'] button",
        "[aria-label='Close']",
        ".close-button",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=1000):
                loc.click(force=True, timeout=2000)
                logger.debug("Overlay iklan ditutup via %s", sel)
        except Exception:
            continue


def ant_select(
    page: Page,
    trigger_selector: str,
    option_text: str,
    *,
    exact: bool = True,
    timeout: int = DEFAULT_TIMEOUT,
) -> None:
    """
    Pilih opsi pada Ant Design Select.
    - trigger_selector: selector container .ant-select (bukan input)
    - option_text: teks opsi yang diharapkan
    - exact=True: wajib cocok exact; jika tidak ada, raise ValueError
    """
    trigger = page.locator(trigger_selector).first
    trigger.wait_for(state="visible", timeout=timeout)
    trigger.click()

    dropdown = page.locator(
        ".ant-select-dropdown:not(.ant-select-dropdown-hidden)"
    ).last
    dropdown.wait_for(state="visible", timeout=timeout)

    # Cari opsi berdasarkan teks exact
    option = dropdown.get_by_text(option_text, exact=exact)
    count = option.count()
    if count == 0:
        # fallback: cari via data-value (case-insensitive)
        option = dropdown.locator(
            f".ant-select-item-option[data-value='{option_text}']"
        )
        if option.count() == 0:
            # jangan memilih acak: gagalkan dengan diagnostik
            available = dropdown.locator(".ant-select-item-option").all_inner_texts()
            raise ValueError(
                f"Opsi '{option_text}' tidak ditemukan. Tersedia: {available}"
            )

    option.first.scroll_into_view_if_needed()
    option.first.click()
    try:
        dropdown.wait_for(state="hidden", timeout=3000)
    except PlaywrightTimeoutError:
        pass
    logger.info("Ant Select '%s' -> '%s' OK", trigger_selector, option_text)


def open_profile_edit_section(page: Page, section_title: str) -> None:
    """
    Buka mode edit pada kartu Profile Details / Skills di /profile/edit.
    Ant Design menggunakan tombol .ant-btn-link dengan ikon svg.
    """
    # Cari kartu berdasarkan judul, lalu tombol edit di dalamnya
    card = page.locator(
        f"div:has(> h3:text-is('{section_title}'))"
    ).first
    if card.count() == 0:
        # fallback: cari berdasarkan teks judul yang mungkin berada di div lain
        card = page.locator(f"text='{section_title}'").locator("..").locator("..")

    edit_btn = card.locator("button.ant-btn-link").first
    edit_btn.wait_for(state="visible", timeout=DEFAULT_TIMEOUT)
    edit_btn.click()
    logger.info("Mode edit '%s' dibuka", section_title)


def fill_date_picker(page: Page, label_text: str, iso_date: str) -> None:
    """
    Isi Ant Design DatePicker. iso_date format YYYY-MM-DD.
    Mendukung input langsung dan pemilihan via panel.
    """
    # Cari input di dekat label
    container = page.locator(f"text='{label_text}'").locator("..").locator("..")
    picker_input = container.locator(".ant-picker-input input").first
    if picker_input.count() == 0:
        picker_input = page.locator(".ant-picker-input input").first

    picker_input.wait_for(state="visible", timeout=DEFAULT_TIMEOUT)
    picker_input.click()
    picker_input.fill(iso_date)
    picker_input.press("Enter")
    logger.info("DatePicker '%s' diisi: %s", label_text, iso_date)


def add_skill(page: Page, skill: str, level: str) -> None:
    """
    Tambah satu pasangan skill + level.
    Asumsi: setelah klik 'Add skill', muncul dua Ant Select (skill & level)
    di dalam container skill.
    """
    # Klik tombol Add skill
    add_btn = page.locator(
        "button:has-text('Add skill'), button:has-text('Tambah skill')"
    ).last
    add_btn.wait_for(state="visible", timeout=DEFAULT_TIMEOUT)
    add_btn.click()

    # Ambil container skill terakhir
    skill_rows = page.locator(".ant-select").all()
    if len(skill_rows) < 2:
        raise RuntimeError("Dropdown skill/level tidak ditemukan setelah Add skill")

    # Asumsi dua Ant Select terakhir: skill dan level
    skill_trigger = page.locator(".ant-select").nth(-2)
    level_trigger = page.locator(".ant-select").nth(-1)

    select_by_trigger(page, skill_trigger, skill)
    select_by_trigger(page, level_trigger, level)
    logger.info("Skill ditambahkan: %s / %s", skill, level)


def select_by_trigger(page: Page, trigger_locator, option_text: str) -> None:
    """Varian ant_select yang menerima Locator trigger langsung."""
    trigger_locator.wait_for(state="visible", timeout=DEFAULT_TIMEOUT)
    trigger_locator.click()
    dropdown = page.locator(
        ".ant-select-dropdown:not(.ant-select-dropdown-hidden)"
    ).last
    dropdown.wait_for(state="visible", timeout=DEFAULT_TIMEOUT)
    option = dropdown.get_by_text(option_text, exact=True)
    if option.count() == 0:
        available = dropdown.locator(".ant-select-item-option").all_inner_texts()
        raise ValueError(f"Opsi '{option_text}' tidak ada. Tersedia: {available}")
    option.first.scroll_into_view_if_needed()
    option.first.click()
    try:
        dropdown.wait_for(state="hidden", timeout=3000)
    except PlaywrightTimeoutError:
        pass


# ---------------------------------------------------------------------------
# Normalisasi data sheet
# ---------------------------------------------------------------------------

def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("62"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = digits[1:]
    return digits


def normalize_dob(raw: str) -> str:
    """'19th October, 2005' -> '2005-10-19'."""
    dt = date_parser.parse(raw, dayfirst=False)
    return dt.strftime("%Y-%m-%d")


def normalize_gender(raw: str) -> str:
    value = raw.strip().lower()
    if value in {"male", "laki-laki", "laki laki", "pria"}:
        return "Male"
    if value in {"female", "perempuan", "wanita"}:
        return "Female"
    return raw.strip()


# ---------------------------------------------------------------------------
# Alur utama
# ---------------------------------------------------------------------------

def process_row(
    page: Page, sheet: SheetRepo, inbox: SmailProInbox, row: int
) -> bool:
    values = sheet.get_row(row)
    first_name = values[2].strip()
    last_name = values[3].strip()
    password = values[4].strip()
    phone = normalize_phone(values[5])
    local_office = values[6].strip()
    referral = values[7].strip()
    dob = normalize_dob(values[8])
    gender = normalize_gender(values[11])
    skills = [s.strip() for s in values[12].split(",") if s.strip()]
    levels = [s.strip() for s in values[13].split(",") if s.strip()]

    if values[9].strip().upper() == "TRUE":
        logger.info("Row %s sudah TRUE, dilewati", row)
        return True

    if not first_name or not last_name or not password:
        logger.error("Row %s: data wajib kosong (nama/password)", row)
        return False

    if len(skills) != len(levels):
        logger.error(
            "Row %s: jumlah Skills (%d) != Skill Levels (%d)",
            row, len(skills), len(levels),
        )
        return False

    email = inbox.create_email()

    try:
        # ---- 1. Auth: email -> OTP -> verify ----
        page.goto(AUTH_LOGIN_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        if "accounts.google.com" in page.url:
            logger.warning("Redirect ke Google terdeteksi, ulangi ke #login")
            page.goto(AUTH_LOGIN_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)

        email_input = page.locator("input[type='email']").first
        email_input.wait_for(state="visible", timeout=DEFAULT_TIMEOUT)
        email_input.fill(email)
        page.get_by_role("button", name=re.compile(r"continue", re.I)).click()

        # Tunggu halaman OTP
        otp_container = page.locator(
            "input[autocomplete='one-time-code'], input[inputmode='numeric']"
        ).first
        otp_container.wait_for(state="visible", timeout=60_000)

        otp = inbox.wait_for_otp()
        otp_inputs = page.locator(
            "input[autocomplete='one-time-code'], input[inputmode='numeric']"
        )
        if otp_inputs.count() >= 6:
            for i, digit in enumerate(otp):
                otp_inputs.nth(i).fill(digit)
        else:
            otp_inputs.first.fill(otp)

        page.get_by_role("button", name=re.compile(r"verify", re.I)).click()
        page.wait_for_url(re.compile(r"aiesec\.org|auth\.aiesec\.org"), timeout=60_000)
        logger.info("OTP terverifikasi untuk row %s", row)

        # ---- 2. Create your AIESEC account ----
        page.locator("input[name*='first'], input[placeholder*='First']").first.fill(first_name)
        page.locator("input[name*='last'], input[placeholder*='Last']").first.fill(last_name)
        page.locator("input[type='password']").first.fill(password)
        page.locator("input[type='tel'], input[name*='phone']").first.fill(phone)

        # Country: Indonesia (Ant Select)
        country_trigger = page.locator(
            ".ant-select:has-text('Country'), .ant-select:has-text('Negara')"
        ).first
        if country_trigger.count() == 0:
            country_trigger = page.locator(".ant-select").first
        select_by_trigger(page, country_trigger, "Indonesia")

        # Local Office (wajib cocok, jangan fallback acak)
        lo_trigger = page.locator(
            ".ant-select:has-text('Local Office'), .ant-select:has-text('LC')"
        ).first
        if lo_trigger.count() == 0:
            raise RuntimeError("Dropdown Local Office tidak ditemukan")
        select_by_trigger(page, lo_trigger, local_office)

        # Referral
        referral_trigger = page.locator(
            ".ant-select:has-text('Referral'), .ant-select:has-text('Referal')"
        ).first
        if referral_trigger.count() == 0:
            raise RuntimeError("Dropdown Referral tidak ditemukan")
        select_by_trigger(page, referral_trigger, referral)

        # Terms checkbox
        terms = page.locator("input[type='checkbox']").last
        if not terms.is_checked():
            terms.check()

        page.get_by_role(
            "button", name=re.compile(r"finish sign.?up", re.I)
        ).click()

        page.wait_for_url(re.compile(r"^https://aiesec\.org"), timeout=60_000)
        page.wait_for_load_state("networkidle")
        logger.info("Sign-up selesai untuk row %s", row)

        # ---- 3. Profile edit ----
        page.goto(PROFILE_EDIT_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        if "auth.aiesec.org" in page.url:
            raise RuntimeError("Sesi tidak terbentuk; /profile/edit redirect ke auth")

        # 3a. Profile Details
        open_profile_edit_section(page, "Profile Details")

        # Gender
        gender_trigger = page.locator(
            ".ant-select:has-text('Gender'), .ant-select:has-text('Jenis Kelamin')"
        ).first
        select_by_trigger(page, gender_trigger, gender)

        # Date of Birth
        fill_date_picker(page, "Date of Birth", dob)

        # Nationality
        nationality_trigger = page.locator(
            ".ant-select:has-text('Nationality'), .ant-select:has-text('Kewarganegaraan')"
        ).first
        select_by_trigger(page, nationality_trigger, "Indonesia")

        page.get_by_role("button", name=re.compile(r"save|simpan", re.I)).click()
        page.wait_for_load_state("networkidle")
        logger.info("Profile Details disimpan")

        # 3b. Skills
        open_profile_edit_section(page, "Skills")
        for skill, level in zip(skills, levels):
            add_skill(page, skill, level)

        page.get_by_role("button", name=re.compile(r"save|simpan", re.I)).click()
        page.wait_for_load_state("networkidle")
        logger.info("Skills disimpan")

        # ---- 4. Update sheet ----
        sheet.mark_success(row, email)
        logger.info("Row %s sukses. Email: %s", row, email)
        return True

    except Exception as exc:
        logger.exception("Row %s gagal: %s", row, exc)
        return False


def run(start_row: int, end_row: Optional[int] = None) -> None:
    sheet = SheetRepo()
    inbox = SmailProInbox()
    end_row = end_row or start_row

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1366, "height": 768},
            locale="en-US",
        )
        page = context.new_page()
        page.set_default_timeout(DEFAULT_TIMEOUT)
        page.set_default_navigation_timeout(NAV_TIMEOUT)

        for row in range(start_row, end_row + 1):
            logger.info("=== Memproses row %s ===", row)
            ok = process_row(page, sheet, inbox, row)
            if not ok:
                logger.warning("Row %s tidak sukses; lanjut ke baris berikutnya", row)

        context.close()
        browser.close()


if __name__ == "__main__":
    # Ubah START_ROW / END_ROW sesuai kebutuhan pengujian
    run(start_row=START_ROW, end_row=START_ROW)
