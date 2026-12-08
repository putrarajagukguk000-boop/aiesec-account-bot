# main.py
"""
AIESEC account automation: sign-up + profile edit + Google Sheets update.
All browser work (AIESEC + SmailPro) uses Playwright — no smailpro-api,
no python-dateutil.

Install:
    pip install playwright gspread google-auth
    python -m playwright install --with-deps chromium

Run:
    xvfb-run --auto-servernum --server-args="-screen 0 1366x768x24" python main.py

Env required:
    GOOGLE_SHEET_ID
    GOOGLE_APPLICATION_CREDENTIALS   (path to service-account json)
Optional:
    START_ROW / END_ROW              (defaults: 4 / 4)
    HEADLESS                         (defaults: 1)
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from typing import Iterable, Optional, Union

import gspread
from google.oauth2.service_account import Credentials
from playwright.sync_api import (
    BrowserContext,
    Locator,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
)
log = logging.getLogger("bot")

SHEET_ID = os.environ["GOOGLE_SHEET_ID"]
SHEET_NAME = "Central Data"
START_ROW = int(os.environ.get("START_ROW", "4"))
END_ROW = int(os.environ.get("END_ROW", str(START_ROW)))
HEADLESS = os.environ.get("HEADLESS", "1") != "0"

AUTH_URL = "https://auth.aiesec.org/users/sign_in#login"
PROFILE_URL = "https://aiesec.org/profile/edit"
SMAILPRO_URL = "https://smailpro.com/"

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

DEFAULT_T = 30_000       # ms
NAV_T = 60_000           # ms
OTP_T = 180              # s

# ---------------------------------------------------------------------------
# Google Sheets
# ---------------------------------------------------------------------------

class SheetRepo:
    def __init__(self) -> None:
        creds = Credentials.from_service_account_file(
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"], scopes=SCOPES
        )
        self.ws = gspread.authorize(creds).open_by_key(SHEET_ID).worksheet(SHEET_NAME)

    def row(self, r: int) -> list[str]:
        vals = self.ws.row_values(r)
        return vals + [""] * (15 - len(vals))

    def set(self, r: int, c: int, v: str) -> None:
        self.ws.update_cell(r, c, v)

    def mark_success(self, r: int, email: str) -> None:
        self.set(r, 10, "TRUE")   # J
        self.set(r, 15, email)    # O


# ---------------------------------------------------------------------------
# Normalisasi data
# ---------------------------------------------------------------------------

def norm_phone(raw: str) -> str:
    d = re.sub(r"\D", "", raw or "")
    if d.startswith("62"):
        d = d[2:]
    elif d.startswith("0"):
        d = d[1:]
    return d


def norm_gender(raw: str) -> str:
    v = (raw or "").strip().lower()
    if v in {"male", "laki-laki", "laki laki", "pria", "m"}:
        return "Male"
    if v in {"female", "perempuan", "wanita", "f"}:
        return "Female"
    return (raw or "").strip()


def norm_dob(raw: str) -> str:
    """'19th October, 2005' -> '2005-10-19'. No external deps."""
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("DOB kosong")
    # ISO fast path
    try:
        return datetime.strptime(raw, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        pass
    # strip ordinals: 1st, 2nd, 3rd, 19th
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", raw, flags=re.I)
    for fmt in (
        "%d %B, %Y", "%d %B %Y",
        "%B %d, %Y", "%B %d %Y",
        "%d/%m/%Y", "%d-%m-%Y",
        "%Y/%m/%d", "%d %b, %Y", "%d %b %Y",
    ):
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"Format DOB tidak dikenali: {raw!r}")


# ---------------------------------------------------------------------------
# SmailPro via Playwright UI
# ---------------------------------------------------------------------------

class SmailProInbox:
    """
    Buka SmailPro di tab terpisah dalam BrowserContext yang sama.
    Semua operasi defensif terhadap overlay iklan.
    """

    def __init__(self, context: BrowserContext) -> None:
        self.ctx = context
        self.tab = context.new_page()
        self.tab.set_default_timeout(DEFAULT_T)
        self.email: Optional[str] = None

    def _dismiss_ads(self) -> None:
        for sel in (
            "div[id^='dismiss-button']",
            "button[aria-label='Close']",
            "button.close",
            ".interstitial button",
            ".ads-close",
        ):
            try:
                el = self.tab.locator(sel).first
                if el.is_visible(timeout=800):
                    el.click(force=True, timeout=1500)
                    log.debug("Overlay ditutup: %s", sel)
            except Exception:
                continue

    def _close_ad_tabs(self) -> None:
        for p in list(self.ctx.pages):
            if p is self.tab or p.is_closed():
                continue
            try:
                url = p.url
                if any(k in url for k in ("doubleclick", "google_ads", "googlesyndication", "adsystem")):
                    p.close()
            except Exception:
                continue

    def create_email(self) -> str:
        log.info("Membuka SmailPro ...")
        self.tab.goto(SMAILPRO_URL, wait_until="domcontentloaded", timeout=NAV_T)
        self._close_ad_tabs()
        self._dismiss_ads()

        # klik tombol generate / refresh
        clicked = False
        for label in ("Refresh", "Generate", "New Email", "Get Email", "Create", "Copy"):
            try:
                btn = self.tab.get_by_role("button", name=re.compile(label, re.I)).first
                if btn.is_visible(timeout=1200):
                    btn.click(timeout=3000)
                    clicked = True
                    log.info("Tombol '%s' diklik", label)
                    break
            except Exception:
                continue
        if not clicked:
            log.warning("Tombol generate tidak terdeteksi, coba ambil field langsung")

        # baca alamat email dari field
        addr = self._read_email_field()
        if not addr:
            raise RuntimeError("Email SmailPro tidak terdeteksi (struktur UI berubah?)")
        self.email = addr
        log.info("Email SmailPro: %s", addr)
        return addr

    def _read_email_field(self, timeout_s: int = 30) -> Optional[str]:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            self._dismiss_ads()
            for loc in (
                self.tab.locator("input[readonly][type='text']").first,
                self.tab.locator("textarea[readonly]").first,
                self.tab.locator("input[type='text']").first,
            ):
                try:
                    if not loc.is_visible(timeout=800):
                        continue
                    val = (loc.input_value() or "").strip()
                    if "@" in val and "." in val:
                        return val
                except Exception:
                    continue
            # fallback: cari teks yang menyerupai email di body
            try:
                txt = self.tab.inner_text("body")
                m = re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", txt)
                if m:
                    return m.group(0)
            except Exception:
                pass
            time.sleep(2)
        return None

    def _refresh_inbox(self) -> None:
        for label in ("Refresh", "Reload", "Check"):
            try:
                btn = self.tab.get_by_role("button", name=re.compile(label, re.I)).first
                if btn.is_visible(timeout=800):
                    btn.click(timeout=2500)
                    return
            except Exception:
                continue
        try:
            self.tab.reload(wait_until="domcontentloaded", timeout=NAV_T)
        except Exception:
            pass

    def wait_for_otp(self, timeout_s: int = OTP_T) -> str:
        if not self.email:
            raise RuntimeError("create_email() belum dipanggil")
        log.info("Menunggu OTP untuk %s ...", self.email)
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            self._close_ad_tabs()
            self._dismiss_ads()
            self._refresh_inbox()
            time.sleep(4)

            body = ""
            try:
                body = self.tab.inner_text("body")
            except Exception:
                pass

            if re.search(r"aiesec", body, re.I) or re.search(r"\botp\b", body, re.I):
                # coba buka email jika perlu (kadang OTP ada di preview)
                m = re.search(r"\b(\d{6})\b", body)
                if m:
                    log.info("OTP ditemukan: %s", m.group(1))
                    return m.group(1)
                # klik item email
                try:
                    self.tab.get_by_text(re.compile("aiesec|otp", re.I)).first.click(timeout=2500)
                    time.sleep(2)
                    body2 = self.tab.inner_text("body")
                    m = re.search(r"\b(\d{6})\b", body2)
                    if m:
                        log.info("OTP ditemukan: %s", m.group(1))
                        return m.group(1)
                except Exception:
                    pass
            time.sleep(2)
        raise TimeoutError(f"OTP tidak diterima dalam {timeout_s}s")

    def close(self) -> None:
        try:
            self.tab.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Ant Design helpers
# ---------------------------------------------------------------------------

Loc = Union[str, Locator]


def _as_loc(page: Page, x: Loc) -> Locator:
    return x if isinstance(x, Locator) else page.locator(x).first


def _visible_dropdown(page: Page) -> Locator:
    return page.locator(".ant-select-dropdown:not(.ant-select-dropdown-hidden)").last


def pick_ant(page: Page, trigger: Loc, option: str, *, exact: bool = True) -> None:
    """Pilih opsi pada Ant Design Select. Raise jika opsi tidak ada."""
    trig = _as_loc(page, trigger)
    trig.wait_for(state="visible", timeout=DEFAULT_T)
    trig.click()

    dd = _visible_dropdown(page)
    dd.wait_for(state="visible", timeout=DEFAULT_T)

    opt = dd.get_by_text(option, exact=exact)
    if opt.count() == 0:
        # fallback by data-value (case-insensitive)
        opt = dd.locator(
            f".ant-select-item-option[data-value='{option}']"
        )
    if opt.count() == 0:
        # case-insensitive text
        opt = dd.locator(
            f".ant-select-item-option:has-text('{option}')"
        )
    if opt.count() == 0:
        available = dd.locator(".ant-select-item-option").all_inner_texts()
        raise ValueError(
            f"Opsi '{option}' tidak ditemukan. Tersedia: {available}"
        )

    opt.first.scroll_into_view_if_needed()
    opt.first.click()
    try:
        dd.wait_for(state="hidden", timeout=3000)
    except PlaywrightTimeoutError:
        pass
    log.info("Select '%s' -> '%s'", option, option)


def find_ant_by_label(page: Page, label: str) -> Optional[Locator]:
    """Cari .ant-select terdekat yang berlabel <label>."""
    # 1) via has-text pada container kecil
    loc = page.locator(
        f"div:has(> label:has-text('{label}')) .ant-select"
    ).first
    if loc.count() > 0:
        return loc
    # 2) fallback: paragraf label diikuti .ant-select
    loc = page.locator(f".ant-select:has-text('{label}')").first
    return loc if loc.count() > 0 else None


def open_edit_section(page: Page, title: str) -> None:
    """Buka mode edit pada kartu dengan judul `title` di /profile/edit."""
    card = page.locator(f"div:has(> h3:text-is('{title}'))").first
    if card.count() == 0:
        card = page.locator(f"div:has-text('{title}')").first

    btn = card.locator("button.ant-btn-link").first
    if btn.count() == 0:
        # fallback: tombol mana pun dengan ikon svg di dalam card
        btn = card.locator("button:has(svg)").first
    btn.wait_for(state="visible", timeout=DEFAULT_T)
    btn.click()
    log.info("Mode edit '%s' dibuka", title)


def fill_date_picker(page: Page, label: str, iso_date: str) -> None:
    """Isi Ant Design DatePicker (default locale MM/DD/YYYY)."""
    container = page.locator(f"div:has(> label:has-text('{label}'))").first
    if container.count() == 0:
        container = page.locator(f"div:has-text('{label}')").first
    inp = container.locator(".ant-picker-input input").first
    if inp.count() == 0:
        inp = page.locator(".ant-picker-input input").first
    inp.wait_for(state="visible", timeout=DEFAULT_T)

    yyyy, mm, dd = iso_date.split("-")
    display = f"{mm}/{dd}/{yyyy}"

    inp.click()
    try:
        inp.fill(display)
    except Exception:
        inp.press_sequentially(display, delay=50)
    inp.press("Enter")
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass
    log.info("DOB '%s' diisi: %s", label, display)


def add_skill(page: Page, skill: str, level: str) -> None:
    before = page.locator(".ant-select").count()
    add = page.get_by_role("button", name=re.compile(r"add skill|add another", re.I)).last
    add.wait_for(state="visible", timeout=DEFAULT_T)
    add.click()
    try:
        page.wait_for_function(
            f"() => document.querySelectorAll('.ant-select').length > {before}",
            timeout=DEFAULT_T,
        )
    except PlaywrightTimeoutError:
        pass
    sels = page.locator(".ant-select")
    if sels.count() < 2:
        raise RuntimeError("Dropdown skill/level tidak muncul setelah Add skill")
    skill_trig = sels.nth(-2)
    level_trig = sels.nth(-1)
    pick_ant(page, skill_trig, skill)
    pick_ant(page, level_trig, level)
    log.info("Skill ditambahkan: %s / %s", skill, level)


def click_save(page: Page) -> None:
    btn = page.get_by_role("button", name=re.compile(r"^(save|simpan|update)", re.I)).first
    btn.wait_for(state="visible", timeout=DEFAULT_T)
    btn.click()
    try:
        page.wait_for_load_state("networkidle", timeout=20_000)
    except PlaywrightTimeoutError:
        pass
    log.info("Save diklik")


# ---------------------------------------------------------------------------
# Alur utama
# ---------------------------------------------------------------------------

def fill_otp(page: Page, otp: str) -> None:
    boxes = page.locator(
        "input[autocomplete='one-time-code'], input[inputmode='numeric']"
    )
    if boxes.count() >= 6:
        for i, d in enumerate(otp):
            boxes.nth(i).fill(d)
    elif boxes.count() == 1:
        boxes.first.fill(otp)
    else:
        # fallback: ketik berurutan
        page.keyboard.type(otp, delay=80)
    verify = page.get_by_role("button", name=re.compile(r"verify|confirm|lanjut", re.I)).first
    verify.wait_for(state="visible", timeout=DEFAULT_T)
    verify.click()


def process_row(page: Page, sheet: SheetRepo, inbox: SmailProInbox, row: int) -> bool:
    v = sheet.row(row)
    first_name = v[2].strip()
    last_name = v[3].strip()
    password = v[4].strip()
    phone = norm_phone(v[5])
    local_office = v[6].strip()
    referral = v[7].strip() or "Other"
    dob = norm_dob(v[8])
    if v[9].strip().upper() == "TRUE":
        log.info("Row %s sudah TRUE, dilewati", row)
        return True
    gender = norm_gender(v[11])
    skills = [s.strip() for s in v[12].split(",") if s.strip()]
    levels = [s.strip() for s in v[13].split(",") if s.strip()]

    if not first_name or not last_name or not password:
        log.error("Row %s: nama/password kosong", row)
        return False
    if len(skills) != len(levels):
        log.error(
            "Row %s: jumlah Skills (%d) != Skill Levels (%d)",
            row, len(skills), len(levels),
        )
        return False

    email = inbox.create_email()

    try:
        # --- 1. Auth ---
        page.goto(AUTH_URL, wait_until="domcontentloaded", timeout=NAV_T)
        if "accounts.google.com" in page.url:
            log.warning("Redirect ke Google, ulangi ke #login")
            page.goto(AUTH_URL, wait_until="domcontentloaded", timeout=NAV_T)

        email_in = page.locator("input[type='email']").first
        email_in.wait_for(state="visible", timeout=DEFAULT_T)
        email_in.fill(email)
        page.get_by_role(
            "button", name=re.compile(r"continue|next|kirim", re.I)
        ).first.click()

        otp_box = page.locator(
            "input[autocomplete='one-time-code'], input[inputmode='numeric']"
        ).first
        otp_box.wait_for(state="visible", timeout=60_000)

        otp = inbox.wait_for_otp()
        fill_otp(page, otp)
        page.wait_for_url(re.compile(r"aiesec\.org"), timeout=60_000)
        log.info("OTP terverifikasi untuk row %s", row)

        # --- 2. Create AIESEC account ---
        page.locator("input[name*='first'], input[placeholder*='First']").first.fill(first_name)
        page.locator("input[name*='last'], input[placeholder*='Last']").first.fill(last_name)
        page.locator("input[type='password']").first.fill(password)
        page.locator("input[type='tel'], input[name*='phone']").first.fill(phone)

        # Country
        country = find_ant_by_label(page, "Country") or find_ant_by_label(page, "Negara")
        if country is None:
            country = page.locator(".ant-select").first
        pick_ant(page, country, "Indonesia")

        # Local Office (wajib exact — jangan fallback acak)
        lo = find_ant_by_label(page, "Local Office") or find_ant_by_label(page, "LC")
        if lo is None:
            raise RuntimeError("Dropdown Local Office tidak ditemukan")
        pick_ant(page, lo, local_office)

        # Referral
        ref = find_ant_by_label(page, "Referral") or find_ant_by_label(page, "Referal")
        if ref is None:
            raise RuntimeError("Dropdown Referral tidak ditemukan")
        pick_ant(page, ref, referral)

        # Terms checkbox
        terms = page.locator("input[type='checkbox']").last
        if not terms.is_checked():
            terms.check()

        page.get_by_role(
            "button", name=re.compile(r"finish sign.?up|finish", re.I)
        ).first.click()
        page.wait_for_url(re.compile(r"^https://aiesec\.org"), timeout=60_000)
        try:
            page.wait_for_load_state("networkidle", timeout=20_000)
        except PlaywrightTimeoutError:
            pass
        log.info("Sign-up selesai untuk row %s", row)

        # --- 3. /profile/edit ---
        page.goto(PROFILE_URL, wait_until="domcontentloaded", timeout=NAV_T)
        if "auth.aiesec.org" in page.url:
            raise RuntimeError("/profile/edit redirect ke auth — sesi tidak terbentuk")

        # 3a. Profile Details
        open_edit_section(page, "Profile Details")

        gender_sel = find_ant_by_label(page, "Gender") or find_ant_by_label(page, "Jenis Kelamin")
        if gender_sel is None:
            raise RuntimeError("Dropdown Gender tidak ditemukan")
        pick_ant(page, gender_sel, gender)

        fill_date_picker(page, "Date of Birth", dob)

        nat = find_ant_by_label(page, "Nationality") or find_ant_by_label(page, "Kewarganegaraan")
        if nat is None:
            raise RuntimeError("Dropdown Nationality tidak ditemukan")
        pick_ant(page, nat, "Indonesia")

        click_save(page)
        log.info("Profile Details disimpan")

        # 3b. Skills
        open_edit_section(page, "Skills")
        for s, lv in zip(skills, levels):
            add_skill(page, s, lv)
        click_save(page)
        log.info("Skills disimpan")

        # --- 4. Sheet ---
        sheet.mark_success(row, email)
        log.info("Row %s sukses (email %s)", row, email)
        return True

    except Exception as e:
        log.exception("Row %s gagal: %s", row, e)
        return False


def run() -> None:
    sheet = SheetRepo()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        ctx = browser.new_context(
            viewport={"width": 1366, "height": 768},
            locale="en-US",
        )
        page = ctx.new_page()
        page.set_default_timeout(DEFAULT_T)
        page.set_default_navigation_timeout(NAV_T)

        inbox = SmailProInbox(ctx)

        for r in range(START_ROW, END_ROW + 1):
            log.info("=== Row %s ===", r)
            process_row(page, sheet, inbox, r)

        inbox.close()
        ctx.close()
        browser.close()


if __name__ == "__main__":
    run()
