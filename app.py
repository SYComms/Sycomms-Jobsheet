"""
SY Comms — Engineer Job Sheets
Mobile-first Streamlit app for engineers on site.

Flow:  log in  →  pick today's job (pulled from Zoho)  →  fill in the sheet
       →  customer + engineer sign on screen  →  "Complete & sync job"
       →  PDF + note saved to the Zoho account, appointment marked complete,
          customer and office emailed.

Files:  app.py (this), zoho_client.py (Zoho API), pdf_builder.py (PDF)
"""
from __future__ import annotations

import hashlib
import hmac
import base64
import html as html_lib
import time
import io
import json
import re
import smtplib
import ssl
import urllib.parse
import uuid
from datetime import date, datetime, time as dtime, timedelta
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
from PIL import Image, ImageOps

from pdf_builder import build_pdf
import zoho_client as _zc
from zoho_client import ZohoClient, ZohoError, demo_jobs

CODE_VERSION = getattr(_zc, "CODE_VERSION", "old")
if CODE_VERSION == "old" or not hasattr(ZohoClient, "is_deals"):
    st.error("zoho_client.py on GitHub is an older version than app.py. Upload all the files from the "
             "latest zip (app.py, zoho_client.py and pdf_builder.py), then reboot the app.")
    st.stop()

UK = ZoneInfo("Europe/London")
DATA = Path(__file__).parent / "data"
DRAFTS = DATA / "drafts"
HISTORY = DATA / "jobsheets"
BUILDS = DATA / "builds"
for _d in (DRAFTS, HISTORY, BUILDS):
    _d.mkdir(parents=True, exist_ok=True)

st.set_page_config(page_title="SY Comms Job Sheets", page_icon="🛠️", layout="centered")

# =====================================================================
#  EDITABLE LISTS — change these to suit the kit you install
# =====================================================================
VISIT_TYPES = [
    "New installation",
    "Fault / repair",
    "Additional equipment / moves & changes",
    "Maintenance / health check",
    "Site survey",
    "Collection / removal of equipment",
]
FAULT_TYPES = {"Fault / repair", "Maintenance / health check"}
COVER_OPTIONS = ["Phone system", "Broadband & network"]

QUOTE_PLATFORM = "UCM"      # the platform quotes from the quotation tool are sold on
PLATFORMS = ["UCM", "Legacy"]
HANDSET_MAKES = ["Grandstream", "Yealink", "Mix", "Other"]
HANDSET_TYPES = ["Desk phone", "Cordless", "DECT", "Softphone"]
SOFTWARE = ["Mobile softphone", "Call recording portal", "Call Scope", "Wallboard"]
FEATURES = ["Voicemail", "Voicemail to email", "Call groups / hunt groups", "Auto-attendant / IVR",
            "Call recording", "Out-of-hours routing", "Call queues", "Music on hold", "Call Scope"]
BB_TYPES = ["Full Fibre (FTTP)", "Fibre to cabinet (FTTC)", "SoGEA", "Ethernet leased line", "4G / 5G", "Other"]
# Broadband packages — same list as the SY Comms pricebook (quoting app). Keep in step with it.
BB_PACKAGES = ["FTTP 40/10 Unlimited", "FTTP 80/20 Unlimited", "FTTP 115/20 Unlimited", "FTTP 160/30 Unlimited",
               "FTTP 220/30 Unlimited", "FTTP 330/50 Unlimited", "FTTP 550/75 Unlimited", "FTTP 1000/115 Unlimited",
               "SOGEA 40/10 Unlimited", "SOGEA 80/20 Unlimited", "Leased Line / Other"]
PROVIDERS = ["SY", "Gamma", "BT Wholesale", "TalkTalk Business", "Zen", "Openreach (via SY)", "Customer's own"]
ROUTERS = ["Draytek Vigor 2927 (FTTP/SoGEA)", "Draytek 2927LAC (FTTP/Leased Line)", "Grandstream GWN7062E (FTTP)",
           "Zyxel DX Series (FTTP)", "TP Link NX200 (4G/5G)", "Customer's own router"]  # pricebook routers
NETWORK_CHECKS = ["Internet working", "Wi-Fi tested", "Wired connection tested", "Speed test completed"]
CALL_TESTS = ["Inbound", "Outbound", "Internal", "Emergency call process explained"]
FAULT_CATEGORIES = ["No inbound calls", "No outbound calls", "No dial tone / handsets offline", "Call quality / one-way audio",
                    "Handset fault", "Voicemail / call routing", "Broadband down", "Slow broadband",
                    "Wi-Fi coverage / drop-outs", "Router fault", "Power / cabling", "Other"]
ROOT_CAUSES = ["Configuration / routing", "Handset hardware", "Router / network equipment", "Cabling / patching",
               "Carrier / provider network fault", "Power issue", "Customer equipment / changes",
               "User training", "No fault found", "Other"]
FAULT_OUTCOMES = ["Resolved", "Temporary fix", "Return visit needed", "Escalated to carrier / provider"]
BILLING = ["Covered under contract", "Chargeable", "Office to confirm"]
# ---- two-stage installs: stage 1 remote build, stage 2 install & handover
BUILD_CHECKS = ["Users & extensions created", "Handsets provisioned (MACs added)", "Call routing / hunt groups set up",
                "IVR / opening hours set up", "Voicemail to email tested", "Call recording / Call Scope set up",
                "Mobile softphone accounts created", "Router pre-configured", "Test calls made",
                "Number porting submitted"]
PORTING = ["No porting", "Port submitted", "Port date confirmed", "Ported"]
TRAINING = ["Answering & transferring calls", "Voicemail", "Hunt groups / call groups", "Opening hours / night mode",
            "Mobile app / Wave softphone installed", "Call recording portal login", "Call Scope"]
EXT_COLS = ["Name", "Extension", "DDI", "Handset", "MAC"]
UNAVAILABLE_REASONS = ["Customer not on site", "Customer declined to sign", "Signed on paper", "Other"]

# =====================================================================
#  SETTINGS / SECRETS
# =====================================================================
def secret(section, key=None, default=None):
    try:
        s = st.secrets[section]
        return s if key is None else s.get(key, default)
    except Exception:
        return default


BRAND = {
    "name": secret("brand", "name", "SY Comms"),
    "phone": secret("brand", "phone", "01743 667419"),
    "email": secret("brand", "email", "hello@sycomms.co.uk"),
    "office_email": secret("brand", "office_email", ""),
    "signoff": secret("brand", "signoff", "Kind regards - Sy Communications"),
    "support_email": secret("brand", "support_email", "support@sycomms.co.uk"),
    # Google review page — the "#lrd=…,3" part opens Google's "write a review" box for SY Comms
    "review_url": secret("brand", "review_url",
                         "https://www.google.com/search?q=sycomms#lrd=0x487a9f872fc7dac5:0xf3f891e916966e23,3,,,,"),
}
SEND_FROM = secret("email", "send_from", "support@sycomms.co.uk")  # every job sheet email goes from here
BRAND["send_from"] = SEND_FROM


def _brand_sw():
    """South Wales Telecoms — overridable under [brand_sw] in Secrets."""
    g = lambda k, d: secret("brand_sw", k, d)
    return {"name": g("name", "South Wales Telecoms"), "phone": g("phone", "01792 004407"),
            "email": g("email", "support@southwalestelecoms.co.uk"),
            "office_email": g("office_email", BRAND["office_email"]),
            "signoff": g("signoff", "Kind regards - South Wales Telecoms"),
            "support_email": g("support_email", "support@southwalestelecoms.co.uk"),
            "review_url": g("review_url", ""),
            "send_from": g("send_from", "support@southwalestelecoms.co.uk")}


_SW = _brand_sw()
BRANDS = {BRAND["name"]: BRAND, _SW["name"]: _SW}
BRAND_NAMES = list(BRANDS)


def B():
    """The brand this job sheet goes out under (chosen per sheet; SY Comms unless picked)."""
    return BRANDS.get((ss.get("F") or {}).get("brand") or "", BRAND)
DEMO = bool(secret("app", "demo_mode", False)) or secret("zoho") is None
ASSIGN_FILE = DATA / "subbie_links.json"
BUILD_FIELD = secret("zoho", "build_completed_field", "Build_Completed")  # Account date field stamped by "Complete build"
LINK_DAYS = {"1 day": 1, "3 days": 3, "7 days": 7, "14 days": 14, "30 days": 30}


# =====================================================================
#  SUBCONTRACTOR ("SUBBIE") LINKS
#  The office creates a signed link for ONE job. The link carries the Zoho booking ID,
#  the subbie's name and an expiry date, sealed with a secret key so it can't be edited
#  or guessed. Whoever opens it sees that one job sheet and nothing else — no login,
#  no diary, no other customers. Nothing needs storing, so links survive app restarts.
# =====================================================================
def _link_key():
    k = secret("app", "link_secret") or secret("app", "admin_password")
    return hashlib.sha256(("sycomms-subbie-links|" + str(k)).encode()).digest() if k else None


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s_: str) -> bytes:
    return base64.urlsafe_b64decode(s_ + "=" * (-len(s_) % 4))


def make_subbie_token(payload: dict) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_link_key(), body.encode(), hashlib.sha256).digest()[:18])
    return f"{body}.{sig}"


def read_subbie_token(tok: str):
    """(payload, None) for a genuine, in-date link; (None, reason) otherwise."""
    key = _link_key()
    if not key:
        return None, "Subcontractor links aren't switched on for this app."
    try:
        body, sig = str(tok).strip().split(".", 1)
        good = _b64(hmac.new(key, body.encode(), hashlib.sha256).digest()[:18])
        if not hmac.compare_digest(good, sig):
            return None, "This link isn't valid. Please check you've copied the whole link, or ask the office for a new one."
        payload = json.loads(_unb64(body))
    except Exception:
        return None, "This link isn't valid. Please check you've copied the whole link, or ask the office for a new one."
    if time.time() > float(payload.get("x") or 0):
        return payload, "This link has expired. Please ask the office for a new one."
    return payload, None


def app_base_url():
    u = secret("app", "public_url")
    if u:
        return str(u).rstrip("/")
    try:
        u = st.context.url or ""
    except Exception:
        u = ""
    return u.split("?")[0].rstrip("/")


def subbie_assignments():
    try:
        return json.loads(ASSIGN_FILE.read_text())
    except Exception:
        return {}


def record_assignment(job_id, info):
    try:
        data = subbie_assignments()
        data[str(job_id)] = info
        ASSIGN_FILE.write_text(json.dumps(data, default=str))
    except OSError:
        pass


def engineer_names():
    """Names offered on the login screen: [app] engineer_names in Secrets, else Zoho users."""
    names = list(secret("app", "engineer_names", []) or [])
    if not names and not DEMO and zoho_client():
        try:
            names = sorted({u["name"] for u in zoho_client().users().values() if u.get("name")})
        except Exception:
            names = []
    return names


@st.cache_resource(show_spinner=False)
def _zoho_for(code_version: str, cfg_json: str):
    return ZohoClient(json.loads(cfg_json))


def zoho_client():
    """One shared Zoho connection, rebuilt automatically whenever the code or the
    [zoho] Secrets change (so a stale connection can never linger after an update)."""
    cfg = secret("zoho")
    over = st.session_state.get("_zoho_over")
    if not cfg and not over:
        return None
    cfg = dict(cfg or {})
    if over:  # a token just made on the Zoho connection page, used before Secrets are updated
        cfg.update(over)
    return _zoho_for(CODE_VERSION, json.dumps(cfg, sort_keys=True, default=str))


# The scope this app needs. Everything it does: read the diary (Deals + Meetings) and customers,
# add the note + PDF, send emails through Zoho, list sending addresses and users.
ZOHO_SCOPE = ("ZohoCRM.modules.ALL,ZohoCRM.settings.emails.READ,ZohoCRM.send_mail.all.CREATE,"
              "ZohoCRM.Files.CREATE,ZohoCRM.users.READ,ZohoCRM.coql.READ")


def _zoho_checks(cfg):
    """Try each thing the app needs with these credentials; returns [(label, ok, note)]."""
    z = ZohoClient(cfg)
    out = []
    tests = [
        ("Log in to Zoho", lambda: z._access_token()),
        ("Read the diary — Deals", lambda: z._req("GET", "Deals", params={"fields": "Deal_Name", "per_page": 1})),
        ("Read the diary — Meetings", lambda: z._req("GET", "Events", params={"fields": "Event_Title", "per_page": 1})),
        ("Read customer accounts", lambda: z._req("GET", "Accounts", params={"fields": "Account_Name", "per_page": 1})),
        ("List sending addresses (hello@, support@…)", lambda: z.from_addresses()),
        ("List Zoho users (names on the login screen)", lambda: z._req("GET", "users", params={"type": "ActiveUsers", "per_page": 1})),
    ]
    for label, fn in tests:
        try:
            fn()
            out.append((label, True, ""))
        except Exception as e:
            out.append((label, False, str(e)[:160]))
        if label == "Log in to Zoho" and not out[-1][1]:
            break
    return out


def zoho_setup_ui(kp="_zt"):
    """Same flow as the quotation tool: copy the scope, paste the grant code, get a refresh token."""
    zs = dict(secret("zoho") or {})
    acc_url = zs.get("accounts_url", "https://accounts.zoho.eu").rstrip("/")
    st.markdown("**1. At api-console.zoho.eu → Self Client → Generate Code, paste this scope:**")
    st.code(ZOHO_SCOPE, language=None, wrap_lines=True)
    st.caption("Set Time Duration to 10 minutes and click Create. The code only works once and expires quickly, "
               "so paste it below straight away.")
    cid = st.text_input("Client ID", value=zs.get("client_id", ""), key=f"{kp}_cid")
    have_cs = zs.get("client_secret", "")
    cs = st.text_input("Client Secret", value="", type="password", key=f"{kp}_cs",
                       placeholder=(f"Leave blank to use the one in Secrets ({len(have_cs)} characters)"
                                    if have_cs else "Paste the client secret"))
    st.markdown("**2. Paste the code Zoho gives you:**")
    code = st.text_input("Grant code", key=f"{kp}_code", placeholder="1000.xxxxxxxx.xxxxxxxx")
    if st.button("Create refresh token", type="primary", key=f"{kp}_make", **FULL):
        clean = lambda v: "".join(str(v or "").split()).strip("\"'")
        cid_c, code_c, cs_c = clean(cid), clean(code), clean(cs or have_cs)
        if not (cid_c and cs_c and code_c):
            st.error("Fill in the Client ID, Client Secret and the grant code first.")
        elif len(cs_c) < 30:
            st.error(f"The Client Secret looks too short ({len(cs_c)} characters — a real one is about 42). "
                     "Nothing was sent to Zoho, so your grant code is still unused. Paste the full secret and try again.")
        else:
            try:
                r = requests.post(f"{acc_url}/oauth/v2/token", timeout=20, data={
                    "grant_type": "authorization_code", "client_id": cid_c, "client_secret": cs_c, "code": code_c})
                try:
                    j = r.json()
                except ValueError:
                    j = None
                if j and j.get("refresh_token"):
                    ss[f"{kp}_result"] = {"rt": j["refresh_token"], "cid": cid_c, "cs": cs_c,
                                          "scope": j.get("scope", "")}
                    ss.pop(f"{kp}_checks", None)
                elif j:
                    ss.pop(f"{kp}_result", None)
                    err = j.get("error", r.status_code)
                    hint = {"invalid_code": "the code has already been used or has expired — generate a fresh one and paste it straight away.",
                            "invalid_client": "the Client ID or Client Secret doesn't match — check they're from the same Self Client.",
                            "invalid_client_secret": "the Client Secret is wrong — paste the full secret."}.get(str(err), "generate a fresh code and try again.")
                    st.error(f"Zoho said '{err}': {hint}")
                else:
                    st.error(f"Zoho rejected the request (status {r.status_code}). Most likely the Client Secret is wrong or cut off.")
            except requests.RequestException as e:
                st.error(f"Couldn't reach Zoho: {e}")

    res = ss.get(f"{kp}_result")
    if res:
        st.success("Refresh token created. In Streamlit → Manage app → Settings → Secrets, replace the "
                   "refresh_token line under [zoho] with this, save, then reboot the app:")
        st.code(f'refresh_token = "{res["rt"]}"', language="toml", wrap_lines=True)
        if res["cid"] != zs.get("client_id", ""):
            st.caption("You used a different Client ID from the one in Secrets — update client_id and client_secret too.")
        c1, c2 = st.columns(2)
        with c1:
            if st.button("Check what it can do", icon=":material/fact_check:", key=f"{kp}_check", **FULL):
                cfg = dict(zs, client_id=res["cid"], client_secret=res["cs"], refresh_token=res["rt"])
                with st.spinner("Checking with Zoho…"):
                    ss[f"{kp}_checks"] = _zoho_checks(cfg)
        with c2:
            if st.button("Use it now (until Secrets are updated)", icon=":material/bolt:", key=f"{kp}_use", **FULL):
                ss["_zoho_over"] = {"client_id": res["cid"], "client_secret": res["cs"], "refresh_token": res["rt"]}
                try:
                    fetch_jobs.clear()
                except NameError:
                    pass
                st.success("This session is now using the new token. Still paste it into Secrets so it sticks.")
        for label, ok, note in ss.get(f"{kp}_checks") or []:
            st.markdown(f"{'✅' if ok else '❌'} **{esc(label)}**" + (f"  \n<span style='color:var(--muted);font-size:.8rem'>{esc(note)}</span>" if note else ""),
                        unsafe_allow_html=True)


def zoho_setup_gate():
    """Office-only panel on the login screen, behind the admin password (or the app password if none is set)."""
    with st.expander("Office: Zoho connection", icon=":material/key:"):
        admin_pw = secret("app", "admin_password") or secret("app", "password")
        if not ss.get("_zoho_admin"):
            pw = st.text_input("Admin password", type="password", key="_zt_admin_pw")
            if st.button("Unlock", key="_zt_admin_go", icon=":material/lock_open:"):
                if admin_pw and hmac.compare_digest(str(admin_pw), (pw or "").strip()):
                    ss["_zoho_admin"] = True
                    st.rerun()
                st.error("That password isn't right.")
            return
        zoho_setup_ui()


# =====================================================================
#  DESIGN
# =====================================================================
CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
:root{--bg:#0A0E1A;--surface:#111827;--surface-2:#161F33;--surface-3:#1C2740;--border:rgba(148,163,184,.14);--border-strong:rgba(148,163,184,.26);--text:#E7EAF3;--muted:#8C98B0;--faint:#5E6A82;--accent:#7C83FF;--accent-2:#38D6F5;--accent-soft:rgba(124,131,255,.14);--good:#34D399;--warn:#FBBF24;--risk:#FB923C;--bad:#F87171;--radius:14px;--grad:linear-gradient(135deg,#7C83FF 0%,#38D6F5 100%);}
html,body,[class*="css"],.stApp,button,input,textarea,select{font-family:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif!important}
.stApp{background:radial-gradient(1200px 500px at 85% -10%,rgba(56,214,245,.07),transparent 60%),radial-gradient(900px 500px at 10% -20%,rgba(124,131,255,.10),transparent 60%),var(--bg)}
[data-testid="stHeader"]{background:transparent}[data-testid="stDecoration"]{display:none}footer{visibility:hidden}
.block-container{padding-top:1.2rem!important;padding-bottom:4rem!important;max-width:880px}
[data-testid="stWidgetLabel"] p{font-size:.74rem!important;font-weight:600!important;color:var(--muted)!important;text-transform:uppercase;letter-spacing:.06em}
[data-testid="stCaptionContainer"]{color:var(--muted)!important}
.st-key-card-login,[class*="st-key-card-"]{background:linear-gradient(180deg,rgba(22,31,51,.85) 0%,rgba(17,24,39,.85) 100%);border:1px solid var(--border)!important;border-radius:var(--radius);padding:20px 20px 16px;box-shadow:0 1px 0 rgba(255,255,255,.03) inset,0 20px 40px -24px rgba(0,0,0,.6);margin-bottom:14px}
[class*="st-key-card-job-done"]{border-color:rgba(52,211,153,.35)!important}
[data-baseweb="input"],[data-baseweb="select"]>div,[data-baseweb="textarea"]{background:var(--surface)!important;border:1px solid var(--border-strong)!important;border-radius:10px!important}
[data-baseweb="input"]:focus-within,[data-baseweb="select"]>div:focus-within,[data-baseweb="textarea"]:focus-within{border-color:var(--accent)!important;box-shadow:0 0 0 3px var(--accent-soft)!important}
[data-baseweb="input"]>div,[data-baseweb="base-input"]{background:transparent!important}
[data-testid="stTextInputRootElement"],[data-testid="stTextAreaRootElement"],[data-testid="stNumberInputContainer"],[data-testid="stDateInputField"],[data-testid="stTimeInputTimeDisplay"],[data-testid="stSelectbox"] [role="group"],[data-testid="stMultiSelect"] [role="group"]{background:var(--surface)!important;border:1px solid var(--border-strong)!important;border-radius:10px!important}
[data-testid="stTextInputRootElement"]:focus-within,[data-testid="stTextAreaRootElement"]:focus-within,[data-testid="stNumberInputContainer"]:focus-within,[data-testid="stDateInputField"]:focus-within,[data-testid="stTimeInputTimeDisplay"]:focus-within,[data-testid="stSelectbox"] [role="group"]:focus-within,[data-testid="stMultiSelect"] [role="group"]:focus-within{border-color:var(--accent)!important;box-shadow:0 0 0 3px var(--accent-soft)!important}
.stButton button,.stDownloadButton button,.stFormSubmitButton button{border-radius:10px!important;font-weight:600!important;border:1px solid var(--border-strong)!important;background:var(--surface-2)!important;color:var(--text)!important;transition:all .15s ease;min-height:44px}
.stButton button:hover,.stDownloadButton button:hover{border-color:var(--accent)!important;transform:translateY(-1px)}
.stButton button[kind="primary"],.stDownloadButton button[kind="primary"],.stFormSubmitButton button,[data-testid="stBaseButton-primary"]{background:var(--grad)!important;border:none!important;color:#0A0E1A!important;box-shadow:0 8px 24px -10px rgba(124,131,255,.8)}
.stButton button[kind="primary"] p,[data-testid="stBaseButton-primary"] p,.stFormSubmitButton button p,.stDownloadButton button[kind="primary"] p{color:#0A0E1A!important;font-weight:700!important}
.stButton button:disabled{opacity:.45;transform:none}
[data-testid="stExpander"] details{background:var(--surface);border:1px solid var(--border)!important;border-radius:12px!important}
[data-testid="stAlert"]{border-radius:12px!important}
/* Dark styling for expander headers, alerts, code boxes and link buttons (doesn't rely on config.toml) */
[data-testid="stExpander"] summary{background:var(--surface)!important;color:var(--text)!important}
[data-testid="stExpander"] summary:hover{background:var(--surface-2)!important}
[data-testid="stExpander"] summary *{color:var(--text)!important}
[data-testid="stAlertContainer"]{background:rgba(124,131,255,.10)!important;border:1px solid rgba(124,131,255,.3)!important;border-radius:12px!important}
[data-testid="stAlertContentSuccess"],[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]){background:rgba(52,211,153,.10)!important;border-color:rgba(52,211,153,.35)!important}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]){background:rgba(251,191,36,.10)!important;border-color:rgba(251,191,36,.35)!important}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]){background:rgba(248,113,113,.10)!important;border-color:rgba(248,113,113,.35)!important}
[data-testid="stCode"] pre{background:var(--surface)!important;color:var(--accent-2)!important;border:1px solid var(--border-strong)!important;border-radius:10px!important}
[data-testid="stCode"] pre *{color:var(--accent-2)!important}
[data-testid="stCode"] button,[data-testid="stCode"] div:has(> button){background:var(--surface-3)!important;color:var(--text)!important}
[data-testid="stBaseLinkButton-secondary"]{background:var(--surface-2)!important;color:var(--text)!important;border:1px solid var(--border-strong)!important;border-radius:10px!important;min-height:44px}
[data-testid="stBaseLinkButton-secondary"] *{color:var(--text)!important}
[data-testid="stBaseLinkButton-secondary"]:hover{border-color:var(--accent)!important}
[data-testid="stCheckbox"] label p{font-size:.92rem}
/* pills + segmented: bigger tap targets */
[data-testid="stButtonGroup"] button{min-height:38px;border-radius:999px!important}
/* Selected options (Yes/No, features, etc.) highlight GREEN */
[data-testid="stButtonGroup"] button[data-selected="true"]{background:rgba(52,211,153,.16)!important;border-color:var(--good)!important;color:var(--good)!important;box-shadow:0 0 0 1px rgba(52,211,153,.35) inset}
[data-testid="stButtonGroup"] button[data-selected="true"] *{color:var(--good)!important}
[data-testid="stButtonGroup"] button:not([data-selected="true"]){background:var(--surface)!important;border-color:var(--border-strong)!important;color:var(--text)!important}
[data-testid="stButtonGroup"] button:not([data-selected="true"]) *{color:var(--text)!important}
/* Force the dark palette even if a browser/theme setting tries to go light */
html,body,.stApp{color-scheme:dark}
.stApp,.stApp p,.stApp label,.stApp li,[data-testid="stMarkdownContainer"]{color:var(--text)}
input,textarea,[data-baseweb="select"] *{color:var(--text)!important;-webkit-text-fill-color:var(--text)}
input::placeholder,textarea::placeholder{color:var(--faint)!important;-webkit-text-fill-color:var(--faint)}
[data-baseweb="popover"] [role="listbox"],[data-baseweb="popover"] ul,[data-baseweb="menu"]{background:var(--surface-2)!important}
[data-baseweb="popover"] li{color:var(--text)!important}
[data-baseweb="popover"] li[aria-selected="true"],[data-baseweb="popover"] li:hover{background:var(--surface-3)!important}
[data-baseweb="calendar"],[data-baseweb="calendar"] *{background-color:var(--surface-2);color:var(--text)}
/* Ticked checkboxes + switched-on toggles: GREEN (never Streamlit's default red) */
[data-testid="stCheckbox"] label[data-selected="true"] > div:first-of-type,[data-testid="stCheckbox"] label:has(input:checked) > div:first-of-type{background:var(--good)!important;border-color:var(--good)!important}
[data-testid="stCheckbox"] label[data-selected="true"] > div:first-of-type svg{color:#0A0E1A!important;stroke:#0A0E1A!important}
[data-testid="stCheckbox"] label:not([data-selected="true"]):not(:has(input[role="switch"])) > div:first-of-type{background:var(--surface)!important;border-color:var(--border-strong)!important}
label[data-selected="true"]:has(input[role="switch"]) > div:first-of-type,label:has(input[role="switch"]:checked) > div:first-of-type{background:var(--good)!important;border-color:var(--good)!important}
label:not([data-selected="true"]):has(input[role="switch"]) > div:first-of-type{background:var(--surface-3)!important}
/* Dropdown lists (select / multiselect) */
[data-testid="stSelectboxVirtualDropdown"],[data-testid="stMultiSelectVirtualDropdown"],[role="listbox"]{background:var(--surface-2)!important;color:var(--text)!important}
[role="option"]{color:var(--text)!important;background:transparent}
[role="option"]:hover,[role="option"][aria-selected="true"],[role="option"][data-focused="true"]{background:var(--surface-3)!important}
[data-baseweb="tag"],[data-testid="stMultiSelectTagsContainer"] > span{background:rgba(52,211,153,.16)!important;color:var(--good)!important;border:1px solid rgba(52,211,153,.4)!important}
[data-baseweb="tag"] *,[data-testid="stMultiSelectTagsContainer"] > span *{color:var(--good)!important;background:transparent!important}
[data-testid="stMultiSelectTagsContainer"] > span,[data-testid="stMultiSelectTagsContainer"] > span > *:first-child{background-color:rgba(52,211,153,.16)!important;border-radius:8px}
/* Icons inside inputs (dropdown arrows, +/-, show-password eye) */
[data-testid="stSelectbox"] svg,[data-testid="stMultiSelect"] svg,[data-testid="stDateInputField"] svg,[data-testid="stTextInputRootElement"] svg{color:var(--muted)!important}
[data-testid^="stNumberInputStep"]{color:var(--text)!important;background:transparent!important;opacity:.85}
[data-testid^="stNumberInputStep"]:disabled{opacity:.3}
[data-testid^="stNumberInputStep"]:not(:disabled):hover{color:var(--text)!important;background:var(--surface-3)!important}
/* Photo upload box */
[data-testid="stFileUploaderDropzone"]{background:var(--surface)!important;border:1px dashed var(--border-strong)!important;border-radius:12px!important}
[data-testid="stFileUploaderDropzone"] button{background:var(--surface-2)!important;color:var(--text)!important;border:1px solid var(--border-strong)!important}
[data-testid="stFileUploaderDropzone"] *{color:var(--muted)}
[data-testid="stFileUploaderDropzone"] button *{color:var(--text)!important}
[data-testid="stFileUploaderFile"] *{color:var(--text)}
/* Alerts / status box stay readable */
[data-testid="stAlert"] *{color:var(--text)!important}
[data-testid="stExpander"] summary *{color:var(--text)!important}
/* hero */
.pe-hero{display:flex;align-items:center;justify-content:space-between;gap:18px;flex-wrap:wrap;padding:4px 2px 18px;margin-bottom:16px;border-bottom:1px solid var(--border)}
.pe-eyebrow{display:inline-flex;align-items:center;gap:8px;font-size:.7rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--accent-2);margin-bottom:8px}
.pe-eyebrow .dot{width:7px;height:7px;border-radius:50%;background:var(--good);box-shadow:0 0 0 4px rgba(52,211,153,.15)}
.pe-eyebrow .dot.demo{background:var(--warn);box-shadow:0 0 0 4px rgba(251,191,36,.15)}
.pe-title{font-size:1.85rem;font-weight:800;letter-spacing:-.035em;line-height:1.1;color:var(--text)}
.pe-title span{background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.pe-sub{color:var(--muted);font-size:.92rem;margin-top:8px;max-width:560px}
.pe-stepper{display:flex;align-items:center;gap:4px;background:var(--surface);border:1px solid var(--border);border-radius:999px;padding:5px;overflow-x:auto;max-width:100%}
.pe-step{display:flex;align-items:center;gap:7px;padding:6px 12px 6px 6px;border-radius:999px;font-size:.78rem;font-weight:600;color:var(--faint);white-space:nowrap}
.pe-step .num{width:22px;height:22px;border-radius:50%;display:grid;place-items:center;font-size:.7rem;font-weight:700;border:1px solid var(--border-strong)}
.pe-step.done{color:var(--muted)}.pe-step.done .num{background:rgba(52,211,153,.14);border-color:rgba(52,211,153,.45);color:var(--good)}
.pe-step.active{background:var(--surface-3);color:var(--text)}.pe-step.active .num{background:var(--grad);border:none;color:#0A0E1A}
.pe-step-sep{width:10px;height:1px;background:var(--border-strong);flex-shrink:0}
.pe-section{display:flex;align-items:center;gap:12px;margin-bottom:14px}
.pe-section .badge{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent);font-weight:800;font-size:.85rem;border:1px solid rgba(124,131,255,.3);flex-shrink:0}
.pe-section .t{font-size:1.05rem;font-weight:700;color:var(--text)}.pe-section .s{font-size:.8rem;color:var(--muted);margin-top:2px}
.pe-chip{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font-size:.74rem;font-weight:600;background:var(--surface-3);color:var(--text);border:1px solid var(--border);white-space:nowrap;margin:0 6px 6px 0}
.pe-chip.accent{background:var(--accent-soft);color:#B9BDFF;border-color:rgba(124,131,255,.3)}
.pe-chip.good{background:rgba(52,211,153,.12);color:var(--good);border-color:rgba(52,211,153,.3)}
.pe-chip.warn{background:rgba(251,191,36,.12);color:var(--warn);border-color:rgba(251,191,36,.3)}
.pe-chip.bad{background:rgba(248,113,113,.12);color:var(--bad);border-color:rgba(248,113,113,.3)}
.pe-logo{width:40px;height:40px;border-radius:12px;background:var(--grad);display:grid;place-items:center;color:#0A0E1A;box-shadow:0 10px 24px -10px rgba(124,131,255,.9);flex-shrink:0}
.pe-login-head{text-align:center;margin:7vh 0 22px}.pe-login-head .pe-logo{width:54px;height:54px;margin:0 auto 16px;border-radius:16px}
.pe-login-head .t{font-size:1.6rem;font-weight:800;letter-spacing:-.03em;color:var(--text)}.pe-login-head .s{color:var(--muted);font-size:.92rem;margin-top:6px}
.pe-brand{display:flex;align-items:center;gap:10px}.pe-brand .n{font-weight:800;color:var(--text);letter-spacing:-.02em}.pe-brand .u{font-size:.78rem;color:var(--muted)}
.job-time{font-size:.8rem;font-weight:700;color:var(--accent-2);letter-spacing:.02em}
.job-title{font-size:1.08rem;font-weight:700;color:var(--text);margin:4px 0 2px}
.job-cust{font-size:.9rem;color:var(--muted);margin-bottom:6px}
.job-addr{display:flex;width:fit-content;max-width:100%;align-items:flex-start;gap:6px;font-size:.88rem;color:var(--accent-2)!important;text-decoration:none!important;margin:2px 0 10px;line-height:1.35}
.job-addr svg{flex-shrink:0;margin-top:2px}.job-addr:hover span{text-decoration:underline}
.pe-note{background:rgba(56,214,245,.07);border:1px solid rgba(56,214,245,.25);border-radius:12px;padding:12px 14px;color:var(--text);font-size:.9rem;margin-bottom:14px}
.pe-note b{color:var(--accent-2);font-size:.72rem;letter-spacing:.08em;text-transform:uppercase;display:block;margin-bottom:4px}
.pe-empty{text-align:center;padding:26px 10px 8px}
.pe-empty .ic{width:52px;height:52px;border-radius:14px;margin:0 auto 12px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent)}
.pe-empty .t{font-weight:700;color:var(--text);font-size:1.05rem}
.pe-empty ol{display:inline-block;text-align:left;color:var(--muted);font-size:.88rem;margin-top:10px}
.pe-step-row{display:flex;align-items:flex-start;gap:12px;padding:10px 0;border-bottom:1px solid var(--border)}
.pe-step-row .ico{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;font-size:.8rem;font-weight:800;flex-shrink:0}
.pe-step-row .ico.ok{background:rgba(52,211,153,.15);color:var(--good)}.pe-step-row .ico.fail{background:rgba(248,113,113,.15);color:var(--bad)}.pe-step-row .ico.skip{background:var(--surface-3);color:var(--muted)}
.pe-step-row .l{font-weight:600;color:var(--text);font-size:.92rem}.pe-step-row .d{color:var(--muted);font-size:.8rem;margin-top:2px}
.pe-dayhead{font-size:.74rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--accent-2);margin:14px 2px 8px}
.pe-siglabel{font-size:.74rem;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;margin:6px 0 6px}
[data-testid="stCheckbox"] [data-testid="stWidgetLabel"] p,[data-testid="stToggle"] [data-testid="stWidgetLabel"] p,.stCheckbox [data-testid="stWidgetLabel"] p{text-transform:none!important;letter-spacing:0!important;font-size:.92rem!important;font-weight:500!important;color:var(--text)!important}
.st-key-topbar{justify-content:space-between;margin-bottom:6px}.st-key-topbar .stButton button{min-height:38px}
@media (max-width:640px){.pe-step:not(.active) .lb{display:none}.pe-step:not(.active){padding:5px}.pe-stepper{width:fit-content}}
@media (max-width:640px){.pe-title{font-size:1.5rem}.block-container{padding-left:12px!important;padding-right:12px!important}[class*="st-key-card-"]{padding:16px 14px 12px}}
"""

ICON_TOOL = ('<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
             'stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0'
             'l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>')
ICON_PIN = ('<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
            'stroke-linecap="round" stroke-linejoin="round"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/>'
            '<circle cx="12" cy="10" r="3"/></svg>')
ICON_CAL = ('<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            'stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/>'
            '<line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>')


def esc(v):
    return html_lib.escape(str(v if v is not None else ""), quote=True)


def render_html(markup, target=None):
    (target or st).markdown("".join(l.strip() for l in markup.splitlines()), unsafe_allow_html=True)


def chip(text, tone=""):
    return f'<span class="pe-chip {tone}">{esc(text)}</span>'


def section_header(num, title, subtitle=""):
    render_html(f'<div class="pe-section"><div class="badge">{num}</div><div><div class="t">{esc(title)}</div>'
                + (f'<div class="s">{esc(subtitle)}</div>' if subtitle else "") + "</div></div>")


FULL = {"width": "stretch"}

st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)

# =====================================================================
#  SIGNATURE PAD (custom component – works with finger or mouse)
# =====================================================================
SIG_JS = r"""
export default function(component) {
  const { parentElement, data, setStateValue } = component;
  let root = parentElement.querySelector('.sig');
  if (root) { root._set = setStateValue; return; }
  root = document.createElement('div');
  root.className = 'sig';
  root._set = setStateValue;
  root.innerHTML = '<canvas></canvas><div class="bar"><span class="hint">Sign above with a finger or mouse</span><button type="button">Clear</button></div>';
  parentElement.appendChild(root);
  const canvas = root.querySelector('canvas');
  const ctx = canvas.getContext('2d');
  const H = 170;
  let drawing = false, last = null, inked = false;
  const dpr = () => window.devicePixelRatio || 1;
  function paintBg() { ctx.save(); ctx.setTransform(1,0,0,1,0,0); ctx.fillStyle = '#ffffff'; ctx.fillRect(0,0,canvas.width,canvas.height); ctx.restore(); }
  function pen() { ctx.lineWidth = 2.4; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.strokeStyle = '#0A0E1A'; ctx.fillStyle = '#0A0E1A'; }
  function drawUrl(url) {
    if (!url) return;
    const img = new Image();
    img.onload = () => { ctx.drawImage(img, 0, 0, canvas.width / dpr(), canvas.height / dpr()); inked = true; root.classList.add('inked'); };
    img.src = url;
  }
  function size() {
    const w = Math.max(220, Math.floor(root.clientWidth || 300));
    if (canvas._w === w) return;
    const snap = inked ? exportPng() : ((data && data.initial) || '');
    canvas._w = w;
    const r = dpr();
    canvas.width = w * r; canvas.height = H * r;
    canvas.style.width = w + 'px'; canvas.style.height = H + 'px';
    ctx.setTransform(r,0,0,r,0,0); paintBg(); pen(); drawUrl(snap);
  }
  function exportPng() {
    const out = document.createElement('canvas');
    const ow = 600, oh = Math.round(600 * H / (canvas.width / dpr()));
    out.width = ow; out.height = oh;
    const o = out.getContext('2d');
    o.fillStyle = '#fff'; o.fillRect(0,0,ow,oh); o.drawImage(canvas, 0, 0, ow, oh);
    return out.toDataURL('image/png');
  }
  function pos(e) { const b = canvas.getBoundingClientRect(); return { x: e.clientX - b.left, y: e.clientY - b.top }; }
  canvas.addEventListener('pointerdown', (e) => {
    drawing = true; canvas.setPointerCapture(e.pointerId); last = pos(e);
    pen(); ctx.beginPath(); ctx.arc(last.x, last.y, 1.1, 0, Math.PI * 2); ctx.fill(); e.preventDefault();
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!drawing) return;
    const p = pos(e); pen(); ctx.beginPath(); ctx.moveTo(last.x, last.y); ctx.lineTo(p.x, p.y); ctx.stroke(); last = p; inked = true;
  });
  const finish = () => { if (!drawing) return; drawing = false; inked = true; root.classList.add('inked'); root._set('png', exportPng()); };
  canvas.addEventListener('pointerup', finish);
  canvas.addEventListener('pointercancel', finish);
  root.querySelector('button').addEventListener('click', () => { paintBg(); inked = false; root.classList.remove('inked'); root._set('png', ''); });
  if (window.ResizeObserver) { new ResizeObserver(size).observe(root); }
  size();
}
"""
SIG_CSS = """
.sig{width:100%}
.sig canvas{display:block;border-radius:12px;border:1.5px dashed #5E6A82;background:#fff;touch-action:none;cursor:crosshair}
.sig.inked canvas{border-style:solid;border-color:#7C83FF}
.sig .bar{display:flex;justify-content:space-between;align-items:center;margin-top:6px;font:12px Inter,system-ui,sans-serif;color:#8C98B0}
.sig button{background:#161F33;color:#E7EAF3;border:1px solid rgba(148,163,184,.26);border-radius:8px;padding:7px 16px;font:600 13px Inter,system-ui,sans-serif;cursor:pointer}
"""
_SIG = st.components.v2.component("sy_signature_pad", js=SIG_JS, css=SIG_CSS)


# =====================================================================
#  SESSION STATE + FORM HELPERS
# =====================================================================
ss = st.session_state
ss.setdefault("screen", "jobs")
ss.setdefault("F", {})
ss.setdefault("job", None)
ss.setdefault("nonce", uuid.uuid4().hex[:6])
ss.setdefault("result", None)
F = ss.F


def wkey(n):
    return f"w_{ss.nonce}_{n}"


def building():
    """True on a stage-1 (remote build) sheet."""
    return (ss.get("job") or {}).get("kind") == "build"


def txt(n, label, placeholder="", **kw):
    F[n] = st.text_input(label, value=F.get(n) or "", key=wkey(n), placeholder=placeholder, **kw)
    return F[n]


def area(n, label, placeholder="", height=110, save=False):
    F[n] = st.text_area(label, value=F.get(n) or "", key=wkey(n), placeholder=placeholder, height=height)
    if save:
        # On phones/tablets a text box only saves when you tap away from it — this button does that
        # (tapping it takes the focus off the box), then confirms it's stored.
        c1, c2 = st.columns([1, 1.6], vertical_alignment="center")
        with c1:
            if st.button("Save notes", key=wkey(f"save_{n}"), icon=":material/save:", **FULL):
                ss[f"_saved_{n}"] = F[n]
                save_draft()
        with c2:
            saved = ss.get(f"_saved_{n}")
            if F[n].strip() and saved is not None and saved == F[n]:
                st.markdown(":green[✓ Saved]")
            elif F[n].strip() and saved is not None:
                st.caption("Changed since last save")
    return F[n]


def num(n, label):
    cur = F.get(n)
    F[n] = st.number_input(label, min_value=0, step=1, value=int(cur) if cur not in (None, "") else 0, key=wkey(n))
    return F[n]


def pick(n, label, options, allow_new=True, placeholder="Choose or type…"):
    opts = list(options)
    cur = F.get(n)
    if cur and cur not in opts:
        opts.append(cur)
    F[n] = st.selectbox(label, opts, index=opts.index(cur) if cur in opts else None, key=wkey(n),
                        placeholder=placeholder, accept_new_options=allow_new)
    return F[n]


def multi(n, label, options):
    cur = [x for x in (F.get(n) or []) if x in options]
    F[n] = st.pills(label, options, selection_mode="multi", default=cur, key=wkey(n)) or []
    return F[n]


def multi_select(n, label, options):
    opts = list(options) + [x for x in (F.get(n) or []) if x not in options]
    F[n] = st.multiselect(label, opts, default=F.get(n) or [], key=wkey(n),
                          placeholder="Choose or type…", accept_new_options=True)
    return F[n]


def one(n, label, options):
    cur = F.get(n) if F.get(n) in options else None
    F[n] = st.segmented_control(label, options, default=cur, key=wkey(n))
    return F[n]


def tm(n, label):
    cur = F.get(n)
    val = datetime.strptime(cur, "%H:%M").time() if cur else None
    v = st.time_input(label, value=val, key=wkey(n), step=300)
    F[n] = v.strftime("%H:%M") if v else ""
    return F[n]


def chk(n, label, default=False, **kw):
    F[n] = st.checkbox(label, value=F.get(n, default), key=wkey(n), **kw)
    return F[n]


def _package_chosen(sx=""):
    """Package picked in the dropdown (sx = which broadband line)."""
    apply_package(ss.F, ss.get(wkey("package" + sx)) or "", sx)


def apply_package(F, pkg, sx=""):
    """Fill in broadband type, provider and expected speeds from a package name (e.g. 'FTTP 80/20')."""
    F["package" + sx] = pkg
    up = pkg.upper()
    if up.startswith("FTTP"):
        F["bb_type" + sx] = "Full Fibre (FTTP)"
    elif up.startswith("SOGEA"):
        F["bb_type" + sx] = "SoGEA"
    elif up.startswith("FTTC"):
        F["bb_type" + sx] = "Fibre to cabinet (FTTC)"
    elif "LEASED" in up or "ETHERNET" in up:
        F["bb_type" + sx] = "Ethernet leased line"
    m = re.search(r"(\d+)\s*/\s*(\d+)", pkg)
    if m:
        F["exp_down" + sx], F["exp_up" + sx] = int(m.group(1)), int(m.group(2))
    if pkg in BB_PACKAGES and not F.get("provider" + sx):
        F["provider" + sx] = "SY"
    for k in ("bb_type", "exp_down", "exp_up", "provider"):
        ss.pop(wkey(k + sx), None)  # redraw those boxes with the new values


# ---------------------------------------------------------------- quote JSON import
_PC_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
_QUOTE_IGNORE = ("q_bank_name", "q_acc_holder", "q_acc_no", "q_sort_code")  # never read bank details


def _qty(v):
    try:
        return int(float(v or 0))
    except (TypeError, ValueError):
        return 0


def _make_of(models):
    """Grandstream / Yealink / Mix / Other from the handset names sold."""
    makes = {("Grandstream" if "grandstream" in m.lower() else "Yealink" if "yealink" in m.lower() else "Other")
             for m in models}
    if not makes:
        return ""
    return makes.pop() if len(makes) == 1 else "Mix"


def read_quote(raw: bytes):
    """Quotation-tool JSON -> (fields for the job sheet, kit summary text, company name)."""
    snap = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(snap, dict) or not any(k.startswith("q_") for k in snap):
        raise ValueError("That doesn't look like a quote saved from the quotation tool.")
    snap = {k: v for k, v in snap.items() if k not in _QUOTE_IGNORE}
    g = lambda k: str(snap.get(k) or "").strip()

    def picked(prefix):
        return {k[len(prefix):]: _qty(v) for k, v in snap.items() if k.startswith(prefix) and _qty(v) > 0}

    desk, cord, heads, other = picked("desk_"), picked("cord_"), picked("hs_"), picked("oth_")
    routers, switches = picked("rt_qty_"), picked("sw_qty_")
    soft = _qty(snap.get("standalone_softphones_key"))
    cord_handsets = {n: q for n, q in cord.items() if not re.search(r"base|repeater", n, re.I)}
    n_handsets = sum(desk.values()) + sum(cord_handsets.values())

    sw = []
    if snap.get("q_sw_studio"):
        sw.append("SY Comms Studio")
    if _qty(snap.get("q_sw_ctd")):
        sw.append(f"Click to Dial ×{_qty(snap.get('q_sw_ctd'))}")
    if _qty(snap.get("q_sw_wb")):
        sw.append(f"Call Recording Dashboard ×{_qty(snap.get('q_sw_wb'))}")
    if soft:
        sw.append(f"Softphone / mobile app users ×{soft}")

    addr_raw = g("q_address")
    pc = _PC_RE.search(addr_raw)
    postcode = f"{pc.group(1)} {pc.group(2)}".upper() if pc else ""
    lines = [l.strip(" ,") for l in addr_raw.replace("\r", "").split("\n") if l.strip(" ,")]
    if postcode:
        lines = [_PC_RE.sub("", l).strip(" ,") for l in lines]
    address = ", ".join(l for l in lines if l)

    contact = g("q_contact").split(" - ")[0].strip()
    bb_prov = g("q_bb_provider")
    has_bb = bool(bb_prov) and not bb_prov.lower().startswith("none")
    has_phones = bool(n_handsets or soft)

    f = {
        "customer_name": g("q_comp_name"), "contact_name": contact, "cust_sign_name": contact,
        "contact_phone": g("q_phone"), "contact_email": g("q_dir_email") or g("q_bill_email"),
        "address": address, "postcode": postcode, "visit_type": "New installation",
        "covered": [c for c, on in (("Phone system", has_phones), ("Broadband & network", has_bb)) if on],
    }
    if has_phones:
        f.update({
            "platform": QUOTE_PLATFORM,
            "handset_models": _make_of(list(desk) + list(cord)),
            "handsets_required": n_handsets,
            "handset_types": [t for t, on in (("Desk phone", bool(desk)), ("DECT", bool(cord_handsets)),
                                               ("Softphone", bool(soft))) if on],
            "users_number": n_handsets + soft,
        })
        # Map what was sold onto the engineer's software buttons
        cats = []
        if soft:
            cats.append("Mobile softphone")
        if _qty(snap.get("q_sw_wb")):
            cats.append("Call recording portal")
        if any(k.startswith("cs_") and v is True for k, v in snap.items()):
            cats.append("Call Scope")
        if _qty(snap.get("wallboard_users_key")) or snap.get("q_wallboard"):
            cats.append("Wallboard")
        f["software_included"] = "Yes" if (sw or cats) else "No"
        if cats:
            qty = {"Mobile softphone": soft, "Call recording portal": _qty(snap.get("q_sw_wb")),
                   "Call Scope": 1, "Wallboard": _qty(snap.get("wallboard_users_key")) or 1}
            f["software_items"] = cats
            for c in cats:
                f[_sw_key(c)] = max(1, qty.get(c) or 1)
        if any(k.startswith("cs_") and v is True for k, v in snap.items()):
            f["features"] = ["Call Scope"]
    if has_bb:
        f["provider"] = bb_prov
        f["_package"] = g("q_bb_package")
        if routers:
            f["router"] = next(iter(routers))
        elif snap.get("router_mode", "Auto-select") == "Auto-select":
            f["router"] = "Draytek Vigor 2927 (FTTP/SoGEA)"

    def kit(label, d):
        return f"{label}: " + ", ".join(f"{q} × {n}" for n, q in d.items()) if d else ""
    summary = [x for x in (
        kit("Desk phones", desk), kit("DECT / cordless", cord),
        f"Softphone / mobile app users: {soft}" if soft else "",
        kit("Headsets", heads), kit("Other hardware", other),
        kit("Router", routers) or (f"Router: {f['router']} (auto-selected)" if f.get("router") else ""),
        kit("Switches", switches),
        f"Broadband: {bb_prov} – {g('q_bb_package')}" if has_bb else "",
        f"Software: {', '.join(sw)}" if sw else "",
        f"Install: {g('q_install_type')}" + (f", {g('q_install_days')} day(s)" if g("q_install_days") else "") if g("q_install_type") else "",
        f"Sites: {g('q_num_sites')}" if _qty(snap.get("q_num_sites")) > 1 else "",
        f"Sold by: {g('q_rep_name')}" if g("q_rep_name") else "",
    ) if x]
    return f, "\n".join(summary), g("q_comp_name")


def apply_quote(fields, summary, overwrite_customer):
    """Put quote details onto the open sheet. Customer boxes are only filled when empty
    (Zoho stays in charge of those) unless this is a brand-new sheet started from the quote."""
    F = ss.F  # the sheet that's open now (may have just been created)
    cust_keys = {"customer_name", "contact_name", "cust_sign_name", "contact_phone", "contact_email", "address", "postcode"}
    for k, v in fields.items():
        if k.startswith("_") or v in (None, "", []):
            continue
        if k in cust_keys and not overwrite_customer and (F.get(k) or "").strip():
            continue
        if k == "covered":
            v = list(dict.fromkeys((F.get("covered") or []) + v))
        F[k] = v
        ss.pop(wkey(k), None)
    if fields.get("_package"):
        apply_package(F, fields["_package"])
        ss.pop(wkey("package"), None)
    if summary:
        ss.job["notes"] = ((ss.job.get("notes") or "").strip() + "\n\nFrom the quote:\n" + summary).strip()
    F["_quote_loaded"] = True
    ss.nonce = uuid.uuid4().hex[:6]  # redraw every box from the updated sheet


def _sw_key(item):
    return "sw_q_" + re.sub(r"[^a-z0-9]+", "_", item.lower()).strip("_")


def software_summary(F):
    """'6 × Mobile softphone, 1 × Call Scope' and the total licence count."""
    parts, total = [], 0
    for it in F.get("software_items") or []:
        q = int(F.get(_sw_key(it)) or 0)
        if q:
            parts.append(f"{q} × {it}")
            total += q
    return ", ".join(parts), total


def software_picker():
    # sheets saved before multi-select: carry the single choice across
    if not F.get("software_items") and F.get("software_name") in SOFTWARE:
        F["software_items"] = [F["software_name"]]
        F.setdefault(_sw_key(F["software_name"]), F.get("licence_count") or 1)
    items = multi("software_items", "Software / application — tap all that apply", SOFTWARE)
    if items:
        cols = st.columns(2)
        for i, it in enumerate(items):
            k = _sw_key(it)
            if not F.get(k):
                F[k] = 1  # newly ticked: start at 1
            with cols[i % 2]:
                num(k, f"{it} — quantity")
    summary, total = software_summary(F)
    F["software_name"], F["licence_count"] = summary, total
    if total:
        st.caption(f"Licence / seat count: **{total}**  ·  {summary}")


# ---------------------------------------------------------------- broadband lines
BB_KEYS = ["bb_site", "package", "bb_type", "bb_type_other", "provider", "exp_down", "exp_up", "meas_down",
           "meas_up", "router", "router_serial", "wan_details", "ssid", "wifi_pw", "wifi_bands", "guest_wifi",
           "guest_ssid", "guest_pw", "network_checks", "coverage_checked", "pw_handover"]


def bb_sx(i):
    """Key suffix for broadband line i: line 1 uses the plain keys (so older sheets and quotes still work)."""
    return "" if i == 0 else f"__{i + 1}"


def bb_lines(F):
    """Every broadband line as its own dict with plain keys (for the PDF and the Zoho note)."""
    out = []
    for i in range(max(1, int(F.get("bb_count") or 1))):
        sx = bb_sx(i)
        out.append({k: F.get(k + sx) for k in BB_KEYS} | {"line_no": i + 1})
    return out


def broadband_line(i, count, n):
    sx = bb_sx(i)
    with st.container(key=f"card-s4-{i}"):
        head = "Broadband & network" if count == 1 else f"Broadband & network — line {i + 1}"
        section_header(f"{n:02d}" if i == 0 else f"{n:02d}.{i + 1}", head,
                       "" if count == 1 else (F.get("bb_site" + sx) or ""))
        if count > 1:
            txt("bb_site" + sx, "Site / location", placeholder="e.g. Main office, Unit 4, Warehouse")
        # Package first — picking one fills in type, provider and expected speeds
        opts = list(BB_PACKAGES)
        cur = F.get("package" + sx)
        if cur and cur not in opts:
            opts.append(cur)
        F["package" + sx] = st.selectbox(
            "Broadband package (from the pricebook)", opts, index=opts.index(cur) if cur in opts else None,
            key=wkey("package" + sx), placeholder="Choose the package, or type another",
            accept_new_options=True, on_change=_package_chosen, args=(sx,))
        one("bb_type" + sx, "Broadband type", BB_TYPES)
        if F.get("bb_type" + sx) == "Other":
            txt("bb_type_other" + sx, "Other broadband type")
        pick("provider" + sx, "Provider", PROVIDERS)
        if building():
            c1, c2 = st.columns(2)
            with c1:
                num("exp_down" + sx, "Expected ↓ Mbps")
            with c2:
                num("exp_up" + sx, "Expected ↑ Mbps")
        else:
            st.caption("Expected speeds fill in from the package — run a speed test and enter what you measured.")
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                num("exp_down" + sx, "Expected ↓ Mbps")
            with c2:
                num("exp_up" + sx, "Expected ↑ Mbps")
            with c3:
                num("meas_down" + sx, "Measured ↓ Mbps")
            with c4:
                num("meas_up" + sx, "Measured ↑ Mbps")
        ed, md = F.get("exp_down" + sx), F.get("meas_down" + sx)
        if ed and md:
            pct = round(100 * md / ed)
            up_txt = ""
            eu, mu = F.get("exp_up" + sx), F.get("meas_up" + sx)
            if eu and mu:
                up_txt = f" · upload {round(100 * mu / eu)}% of expected"
            render_html(chip(f"Download {pct}% of expected{up_txt}", "good" if pct >= 80 else "warn"))
        c1, c2 = st.columns(2)
        with c1:
            pick("router" + sx, "Router make / model", ROUTERS)
        with c2:
            txt("router_serial" + sx, "Router serial number")
        txt("wan_details" + sx, "WAN / ONT details", placeholder="e.g. ONT serial, PPPoE username, static IP")
        c1, c2 = st.columns(2)
        with c1:
            txt("ssid" + sx, "Wi-Fi SSID / network name")
        with c2:
            txt("wifi_pw" + sx, "Wi-Fi password", type="password")
        one("wifi_bands" + sx, "Wi-Fi band(s)", ["2.4 GHz", "5 GHz", "Both"])
        one("guest_wifi" + sx, "Guest Wi-Fi enabled?", ["Yes", "No", "N/A"])
        if F.get("guest_wifi" + sx) == "Yes":
            c1, c2 = st.columns(2)
            with c1:
                txt("guest_ssid" + sx, "Guest SSID")
            with c2:
                txt("guest_pw" + sx, "Guest password", type="password")
        if building():
            st.caption("Wi-Fi details are saved with the build so the installer has them on site.")
        else:
            multi("network_checks" + sx, "Network checks", NETWORK_CHECKS)
            c1, c2 = st.columns(2)
            with c1:
                one("coverage_checked" + sx, "Wi-Fi coverage / signal checked", ["Yes", "No"])
            with c2:
                one("pw_handover" + sx, "Password handed over securely", ["Yes", "No"])
        if i > 0 and i == count - 1:
            if st.button(f"Remove line {i + 1}", icon=":material/delete:", key=wkey(f"bb_remove_{i}")):
                for k in BB_KEYS:
                    F.pop(k + sx, None)
                    ss.pop(wkey(k + sx), None)
                F["bb_count"] = count - 1
                st.rerun()


def set_now(n):
    F[n] = datetime.now(UK).strftime("%H:%M")
    ss.pop(wkey(n), None)


def signature(n, label):
    render_html(f'<div class="pe-siglabel">{esc(label)}</div>')
    res = _SIG(key=wkey(f"sig_{n}"), data={"initial": F.get(n) or ""}, on_png_change=lambda: None)
    v = res.get("png") if res is not None else None
    if v is not None:
        F[n] = v


# =====================================================================
#  STORAGE (drafts + finished sheets) — best-effort, on the app server
# =====================================================================
def _safe(s):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(s))[:80]


def draft_path(job):
    return DRAFTS / f"{_safe(job['id'])}.json"


def save_draft():
    job = ss.job
    if not job:
        return
    blob = json.dumps({"F": F, "job": job}, default=str)
    h = hashlib.md5(blob.encode()).hexdigest()
    if ss.get("_draft_hash") != h:
        try:
            draft_path(job).write_text(blob)
            ss["_draft_hash"] = h
        except OSError:
            pass


def load_draft(job):
    p = draft_path(job)
    if p.exists():
        try:
            return json.loads(p.read_text()).get("F")
        except Exception:
            return None
    return None


def history(engineer_name, days=7):
    out = []
    cutoff = date.today() - timedelta(days=days)
    for p in sorted(HISTORY.glob("*.json"), reverse=True):
        try:
            rec = json.loads(p.read_text())
        except Exception:
            continue
        if rec.get("engineer") == engineer_name and rec.get("visit_date", "") >= cutoff.isoformat():
            out.append(rec)
    return out


def done_job_ids(after=0.0, only_ok=False):
    """IDs of jobs with a job sheet sent (only those sent after `after`, a unix time, if given;
    with only_ok, only sends where nothing failed)."""
    ids = set()
    for p in HISTORY.glob("*.json"):
        try:
            rec = json.loads(p.read_text())
            if after and datetime.fromisoformat(rec.get("synced_at")).timestamp() < after:
                continue
            if only_ok and any(st_[1] is False for st_ in rec.get("steps") or []):
                continue
            ids.add(rec.get("job_id"))
        except Exception:
            pass
    return ids


# =====================================================================
#  LOGIN — one shared app password, then the engineer gives their name.
#  Fails closed: if [app] password isn't set in Secrets, nobody gets in.
# =====================================================================
def login_screen():
    render_html(f'<div class="pe-login-head"><div class="pe-logo">{ICON_TOOL}</div>'
                f'<div class="t">{esc(BRAND["name"])} Job Sheets</div>'
                '<div class="s">Engineer site visits — fill in, sign off, sync to Zoho.</div></div>')
    app_pw = secret("app", "password")
    with st.container(key="card-login"):
        if not app_pw:
            st.error("The app password isn't set yet. Add password under [app] in the app's Secrets.")
            st.stop()
        names = engineer_names()
        with st.form("login"):
            if names:
                who = st.selectbox("Your name", names, index=None, accept_new_options=True,
                                   placeholder="Pick or type your name")
            else:
                who = st.text_input("Your name", placeholder="e.g. Dave Jones")
            pw = st.text_input("App password", type="password")
            ok = st.form_submit_button("Log in", **FULL)
        if ok:
            who = (who or "").strip()
            admin_pw = secret("app", "admin_password")
            is_admin = bool(admin_pw) and str(admin_pw) != str(app_pw) and hmac.compare_digest(str(admin_pw), pw.strip())
            if not (is_admin or hmac.compare_digest(str(app_pw), pw.strip())):
                st.error("That password isn't right.")
            elif len(who) < 2:
                st.error("Please enter your name — it goes on the job sheet.")
            else:
                ss.engineer = {"name": who.title() if who.islower() else who, "email": "", "admin": is_admin}
                st.rerun()
        st.caption("Office staff: log in with the office password to send jobs to subcontractors.")
    zoho_setup_gate()
    st.stop()


def subbie_stop(title, msg):
    render_html(f'<div class="pe-login-head"><div class="pe-logo">{ICON_TOOL}</div>'
                f'<div class="t">{esc(title)}</div><div class="s">{esc(msg)}</div></div>')
    with st.container(key="card-login"):
        st.markdown(f"Need help? Call the office on **{esc(BRAND['phone'])}** or email "
                    f"**{esc(BRAND['support_email'])}**.")
    st.stop()


def link_customer(payload):
    """(module, id) of the customer a link belongs to — carried in newer links, looked up for older ones."""
    if payload.get("a"):
        return payload.get("am") or "Accounts", payload["a"]
    try:
        return zoho_client().customer_for_link(payload.get("n", ""), float(payload.get("t") or 0))
    except ZohoError:
        return None


def resolve_link(payload):
    """Load the job a subbie link points at: the office's re-link if there is one, else the original booking,
    else (booking deleted) the customer's account. The job keeps the link's original ID so drafts and the
    'already sent' check carry on working whichever booking it ends up on."""
    z = zoho_client()
    try:
        target = z.relink_for(payload.get("k"))
    except ZohoError:
        target = None
    m, i = (target["m"], target["i"]) if target else (payload["m"], payload["i"])
    try:
        job = z.load_job(m, i)
        if target:
            job["notes"] = ("Note: the office has updated the booking for this job — the details below are the latest."
                            + ("\n\n" + job["notes"] if job.get("notes") else ""))
    except ZohoError as e:
        if "no longer exists" not in str(e):
            raise
        cust = link_customer(payload)
        if not cust:
            raise
        job = z.load_job(*cust)
        job["title"] = "Install / site visit"
        if payload.get("w"):
            job["start"] = payload["w"]
        job["notes"] = ("Note: the diary booking for this job has been changed in Zoho since this link was sent — "
                        "carry on as normal, the job sheet still goes to the right customer."
                        + ("\n\n" + job["notes"] if job.get("notes") else ""))
    job["booking"] = {"m": job.get("module"), "i": job.get("id")}
    job["id"] = payload["i"]
    return job


def subbie_entry(tok):
    """Someone opened a subcontractor link: show that one job and nothing else."""
    if ss.get("subbie_token") == tok and "engineer" in ss:
        return  # already set up in this browser session
    payload, err = read_subbie_token(tok)
    if err:
        subbie_stop("Link not available", err)
    for k in list(ss.keys()):  # a fresh, locked-down session — nothing from any earlier login
        del ss[k]
    if payload["i"] in done_job_ids(after=float(payload.get("t") or 0), only_ok=True):
        subbie_stop("Job sheet already sent", "This job sheet has been completed and sent to the office. "
                    "If something needs changing, please contact the office.")
    try:
        if payload["m"] == "Demo":
            day = date.fromisoformat(payload["i"][-10:])
            job = next(j for j in demo_jobs(day, payload["n"]) if j["id"] == payload["i"])
        else:
            if not zoho_client():
                subbie_stop("Link not available", "The app isn't connected to Zoho at the moment.")
            with st.spinner("Loading your job…"):
                job = resolve_link(payload)
    except ZohoError as e:
        if "no longer exists" in str(e):
            subbie_stop("Job not found", "The booking for this job has been removed or moved in Zoho since this link "
                        "was sent. Please ask the office to re-link it (your link will then work again).")
        subbie_stop("Job not found", f"We couldn't load this job ({e}). Please contact the office.")
    except (StopIteration, ValueError) as e:
        subbie_stop("Job not found", f"We couldn't load this job ({e}). Please contact the office.")
    if payload.get("s"):
        job["notes"] = ("Instructions from the office:\n" + payload["s"].strip()
                        + ("\n\n" + job["notes"] if job.get("notes") else ""))
    if payload.get("br") in BRANDS:
        job["brand"] = payload["br"]
    ss.engineer = {"name": payload["n"], "email": "", "subbie": True, "assigned_by": payload.get("b", "")}
    ss.subbie_token = tok
    ss.subbie = payload
    ss["_subbie_job"] = job


_tok = st.query_params.get("job")
if _tok:
    subbie_entry(_tok)
elif ss.get("subbie_token"):  # link removed from the address bar: lock the session again
    for _k in list(ss.keys()):
        del ss[_k]

if "engineer" not in ss:
    login_screen()

ENG = ss.engineer
IS_SUBBIE = bool(ENG.get("subbie"))
IS_ADMIN = bool(ENG.get("admin")) and not IS_SUBBIE


# =====================================================================
#  JOB LIST
# =====================================================================
@st.cache_data(ttl=120, show_spinner=False)
def fetch_jobs(day_iso: str, _client, sources: str, conn: str = ""):
    jobs = _client.list_jobs(date.fromisoformat(day_iso))
    return jobs, list(_client.last_warnings)


def job_record(job):
    """(module, id) of the Zoho record the job sheet is saved to — an Account, or a Lead."""
    job = job or {}
    rid = job.get("record_id") or job.get("account_id")
    return (job.get("record_module") or "Accounts"), rid


def is_linked(job):
    return bool(job_record(job)[1]) and (job or {}).get("module") != "Demo" and not DEMO


def is_mine(job):
    e = job.get("engineer") or {}
    my_email = (ENG.get("email") or "").lower()
    if my_email and e.get("email") and e["email"] == my_email:
        return True
    if ENG.get("zoho_user_id") and e.get("id") == str(ENG["zoho_user_id"]):
        return True
    return bool(e.get("name")) and e["name"].strip().lower() == ENG["name"].strip().lower()


def fmt_time(iso):
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).astimezone(UK).strftime("%H:%M")
    except ValueError:
        return ""


def fmt_day(iso):
    try:
        d = datetime.fromisoformat(iso).astimezone(UK).date()
    except (TypeError, ValueError):
        return "No date"
    return "Today" if d == date.today() else ("Tomorrow" if d == date.today() + timedelta(days=1) else d.strftime("%A %-d %B"))


def guess_visit(job):
    t = " ".join(str(job.get(k) or "") for k in ("title", "service", "notes")).lower()
    if any(w in t for w in ("fault", "repair", "not working", "no dial", "down", "issue")):
        return "Fault / repair"
    if any(w in t for w in ("survey",)):
        return "Site survey"
    if any(w in t for w in ("health", "maint", "check")):
        return "Maintenance / health check"
    if any(w in t for w in ("move", "additional", "add ", "extra")):
        return "Additional equipment / moves & changes"
    if any(w in t for w in ("collect", "removal", "cease")):
        return "Collection / removal of equipment"
    return "New installation"


def guess_cover(job, vt):
    if vt == "New installation":
        return list(COVER_OPTIONS)
    t = " ".join(str(job.get(k) or "") for k in ("title", "service", "notes")).lower()
    out = []
    if any(w in t for w in ("phone", "call", "handset", "inbound", "outbound", "dial", "voicemail", "extension")):
        out.append("Phone system")
    if any(w in t for w in ("broadband", "wifi", "wi-fi", "internet", "router", "fibre", "network")):
        out.append("Broadband & network")
    return out


def new_ref():
    return f"JS-{datetime.now(UK):%y%m%d}-{uuid.uuid4().hex[:4].upper()}"


def open_job(job):
    if job.get("module") not in ("Demo", "Manual") and not job.get("hydrated"):
        try:
            with st.spinner("Pulling customer details from Zoho…"):
                job = zoho_client().hydrate(job)
        except ZohoError as e:
            ss["flash"] = ("warn", f"Couldn't pull everything from Zoho ({e}). Fill in any gaps by hand.")
    vt = guess_visit(job)
    start = job.get("start")
    vdate = datetime.fromisoformat(start).astimezone(UK).date() if start else date.today()
    fresh = {
        "customer_name": job.get("account_name") or job.get("for_name") or "",
        "account_number": job.get("account_number", ""),
        "job_no": new_ref(),
        "address": job.get("address") or job.get("appt_address") or "",
        "postcode": job.get("postcode", ""),
        "contact_name": job.get("contact_name", ""),
        "contact_phone": job.get("contact_phone", ""),
        "contact_email": job.get("contact_email", ""),
        "visit_date": vdate.isoformat(),
        "engineer": ENG["name"],
        "visit_type": vt,
        "covered": guess_cover(job, vt),
        "fault_reported": job.get("notes", "") if vt in FAULT_TYPES else "",
        "cust_sign_name": job.get("contact_name", ""),
        "email_customer": True, "email_office": True, "save_zoho": True, "mark_complete": True,
    }
    if vt == "New installation" and "build" not in job:
        b = fetch_build(job)
        job["build"] = b  # None = looked, nothing built yet
        if b:
            apply_build(fresh, b)
    if job.get("brand") in BRANDS:  # chosen by the office on the subbie link
        fresh["brand"] = job["brand"]
    _start_sheet(job, fresh)


def _start_sheet(job, fresh, restored_msg="Picked up where you left off — your unfinished sheet was restored."):
    draft = load_draft(job)
    if draft:
        fresh.update(draft)
        ss["flash"] = ("info", restored_msg)
    fresh["_ext_seed"] = [dict(r) for r in (fresh.get("extensions") or [])]
    ss.F = fresh
    ss.job = job
    ss.nonce = uuid.uuid4().hex[:6]
    ss.photos = []
    ss.pop("_draft_hash", None)
    ss.pop("preview_pdf", None)
    ss.screen = "sheet"


# ---------------------------------------------------------------- stage 1 / stage 2 builds
_BUILD_SKIP = {"customer_name", "account_number", "job_no", "address", "postcode", "contact_name", "contact_phone",
               "contact_email", "visit_date", "engineer", "visit_type", "work_done", "build_checks", "build_ready",
               "porting", "port_date", "handsets_provisioned", "cust_sign_name"}


def build_payload():
    """What 'Complete build' saves to the customer's account (Wi-Fi passwords included, for the installer)."""
    keep = {k: v for k, v in F.items()
            if not k.startswith(("_", "sig_", "meas_")) and k not in
            ("email_customer", "email_office", "save_zoho", "mark_complete", "include_pw_customer",
             "cust_unavailable", "unavailable_reason", "show_fault")}
    return {"_meta": {"type": "sycomms-build", "version": 1, "ref": F.get("job_no"),
                      "built_by": ENG["name"], "built_at": datetime.now(UK).isoformat(timespec="minutes"),
                      "customer": F.get("customer_name")},
            "F": keep}


def fetch_build(job):
    """Latest stage-1 build saved on this customer (Zoho attachment, or the local copy in demo mode)."""
    try:
        if DEMO or job.get("module") == "Demo":
            p = BUILDS / f"{_safe(job.get('account_id') or '')}.json"
            return json.loads(p.read_text()) if job.get("account_id") and p.exists() else None
        rmod, rid = job_record(job)
        if not rid or not zoho_client():
            return None
        with st.spinner("Checking for a completed build…"):
            return zoho_client().latest_build(rid, rmod)
    except Exception:
        return None


def apply_build(fresh, b):
    """Pre-fill an install sheet from the build (customer details from Zoho win; blanks get filled)."""
    bf = (b or {}).get("F") or {}
    for k, v in bf.items():
        if k in _BUILD_SKIP:
            if k in ("address", "postcode", "contact_name", "contact_phone", "contact_email") and v and not fresh.get(k):
                fresh[k] = v
            continue
        if v not in (None, "", [], 0):
            fresh[k] = v
    if bf.get("covered"):
        fresh["covered"] = bf["covered"]


def open_build(details: dict, title="System build"):
    """Stage 1: open a remote build sheet for one customer."""
    rid = details.get("record_id") or details.get("account_id") or uuid.uuid4().hex[:8]
    job = {"id": f"build-{rid}", "module": details.pop("_module", "Manual"), "kind": "build", "title": title,
           "start": None, "end": None, "status": "", "hydrated": True, **details}
    fresh = {
        "customer_name": job.get("account_name") or "",
        "account_number": job.get("account_number", ""),
        "job_no": f"BLD-{datetime.now(UK):%y%m%d}-{uuid.uuid4().hex[:4].upper()}",
        "address": job.get("address") or "", "postcode": job.get("postcode", ""),
        "contact_name": job.get("contact_name", ""), "contact_phone": job.get("contact_phone", ""),
        "contact_email": job.get("contact_email", ""),
        "visit_date": date.today().isoformat(), "engineer": ENG["name"],
        "visit_type": "New installation", "covered": list(COVER_OPTIONS),
    }
    prev = details.get("_prev_build") or fetch_build(job)
    job.pop("_prev_build", None)
    if prev:  # re-opening a customer that was built before: start from that build
        bf = prev.get("F") or {}
        fresh.update({k: v for k, v in bf.items() if k not in ("job_no", "visit_date", "engineer")})
        fresh["job_no"] = bf.get("job_no") or fresh["job_no"]
        ss["flash"] = ("info", f"This customer already has a build ({bf.get('job_no') or 'earlier'}) — "
                               "it's loaded so you can update it. Completing it again saves a new version.")
    _start_sheet(job, fresh, "Picked up where you left off — your unfinished build was restored.")


def subbie_panel(job):
    """Office only: make a private link so a subcontractor can fill in this one job sheet."""
    jid = str(job["id"])
    sent = subbie_assignments().get(jid)
    label = "Send to a subbie" + (f"  ·  sent to {sent['name']}" if sent else "")
    with st.expander(label, icon=":material/person_add:"):
        if not _link_key():
            st.warning("Add admin_password (or link_secret) under [app] in Secrets to switch subbie links on.")
            return
        with st.form(f"subbie_form_{jid}", border=False):
            name = st.text_input("Subcontractor's name", placeholder="e.g. Dave Jones — goes on the job sheet")
            days = st.segmented_control("Link works for", list(LINK_DAYS), default="7 days", key=f"sub_days_{jid}")
            brand = st.segmented_control("Job sheet branded as", BRAND_NAMES, default=BRAND_NAMES[0],
                                         key=f"sub_brand_{jid}", required=True)
            note = st.text_area("Instructions for them (optional)", max_chars=400, height=80,
                                placeholder="e.g. Key safe code is with reception. Ask for Laura on arrival.")
            go = st.form_submit_button("Create subbie link", icon=":material/link:", **FULL)
        if go:
            name = " ".join((name or "").split())
            if len(name) < 2:
                st.error("Enter the subcontractor's name — it goes on the job sheet.")
            else:
                now = time.time()
                exp = now + LINK_DAYS.get(days or "7 days", 7) * 86400
                full, rmod, rid = job, None, None
                if not DEMO and job.get("module") != "Demo":
                    try:  # find the customer, so the link still works if the booking is later deleted
                        full = zoho_client().hydrate(dict(job)) if not job.get("hydrated") else job
                        rmod, rid = job_record(full)
                    except ZohoError:
                        pass
                payload = {"m": job["module"], "i": jid, "n": name, "b": ENG["name"],
                           "t": int(now), "x": int(exp), "s": (note or "").strip()[:400],
                           "k": uuid.uuid4().hex[:6], "br": brand or BRAND_NAMES[0]}
                if rid:
                    payload |= {"a": str(rid), "am": rmod,
                                "w": (full.get("start") or "")[:25], "c": (full.get("account_name") or "")[:60]}
                tok = make_subbie_token(payload)
                base = app_base_url()
                url = f"{base}/?job={tok}" if base else f"?job={tok}"
                until = datetime.fromtimestamp(exp, UK).strftime("%a %-d %b, %H:%M")
                ss.setdefault("sub_links", {})[jid] = {"url": url, "name": name, "until": until}
                record_assignment(jid, {"name": name, "by": ENG["name"], "at": datetime.now(UK).isoformat(),
                                        "until": until})
                if rid:
                    try:  # leave a note on the customer's Zoho record so the office can see who's going
                        with st.spinner("Noting it on the Zoho account…"):
                            if rid:
                                zoho_client().add_note(
                                    rid, f"Job sent to subcontractor – {name} [link {payload['k']}]",
                                    f"{job.get('title') or 'Job'} was sent to subcontractor {name} by {ENG['name']} "
                                    f"to complete the job sheet. Their link works until {until}."
                                    + (f"\n\nInstructions given: {note.strip()}" if (note or '').strip() else "")
                                    + f"\n\n[booking {job['module']}:{jid}] [until {int(exp)}]",
                                    module=rmod)
                    except ZohoError:
                        pass
        made = ss.get("sub_links", {}).get(jid)
        if made:
            st.success(f"Link ready for {made['name']} — works until {made['until']}.")
            st.caption("Copy the link below (or use the copy icon on the box), or send it straight from here:")
            st.code(made["url"], language=None, wrap_lines=True)
            cust = job.get("for_name") or job.get("title") or "the job"
            when = f" on {fmt_day(job['start'])} at {fmt_time(job['start'])}" if job.get("start") else ""
            msg = (f"Hi {made['name'].split(' ')[0]}, here's the job sheet for {cust}{when}. "
                   f"Open this link on site, fill it in and get the customer to sign: {made['url']}")
            q = urllib.parse.quote
            c1, c2, c3 = st.columns(3)
            c1.link_button("Email", f"mailto:?subject={q('Job sheet – ' + cust)}&body={q(msg)}",
                           icon=":material/mail:", **FULL)
            c2.link_button("Text", f"sms:?&body={q(msg)}", icon=":material/sms:", **FULL)
            c3.link_button("WhatsApp", f"https://wa.me/?text={q(msg)}", icon=":material/chat:", **FULL)
        elif sent:
            st.caption(f"Already sent to {sent['name']} by {sent.get('by', 'the office')} — link works until "
                       f"{sent.get('until', '?')}. Creating a new link doesn't cancel the old one.")


# =====================================================================
#  OFFICE: CHECK & RE-LINK SUBBIE LINKS (the subbie's URL never changes)
# =====================================================================
def _fmt_start(v):
    try:
        return datetime.fromisoformat(str(v)).astimezone(UK).strftime("%a %-d %b %Y, %H:%M")
    except (ValueError, TypeError):
        return str(v or "")[:16] or "no date"


def _customer_name(z, mod, rid):
    try:
        r = z._get_record(mod, rid)
        return r.get("Account_Name") or r.get("Company") or r.get("Full_Name") or "Customer"
    except ZohoError:
        return "Customer"


def check_links():
    """Every unexpired link sent in the last 45 days (from the notes it left in Zoho) and whether
    the booking it points at still exists."""
    z = zoho_client()
    seen, out, now = set(), [], time.time()
    for n in z.link_notes():
        mk = re.search(r"\[link ([0-9a-f]+)\]", n["title"])
        mb = re.search(r"\[booking (\w+):(\d+)\]", n["content"])
        mu = re.search(r"\[until (\d+)\]", n["content"])
        if not mk or not mb or mk.group(1) in seen:
            continue  # links made before this update can be re-linked by pasting them below
        seen.add(mk.group(1))
        if mu and float(mu.group(1)) < now:
            continue
        name = n["title"].split("–", 1)[-1].split("[link")[0].strip()
        try:
            target = z.relink_for(mk.group(1))
        except ZohoError:
            target = None
        m, i = (target["m"], target["i"]) if target else (mb.group(1), mb.group(2))
        out.append({"k": mk.group(1), "n": name, "m": m, "i": i, "relinked": bool(target),
                    "am": n["parent_module"], "a": n["parent_id"], "sent": n["created"],
                    "ok": z.booking_exists(m, i)})
    return out


def relink_editor(r):
    z = zoho_client()
    if not r.get("a"):
        st.error("Couldn't work out which customer this link is for. Please send them a new link instead.")
        return
    if "cust" not in r:
        r["cust"] = _customer_name(z, r["am"], r["a"])
        r["ok"] = r.get("ok", z.booking_exists(r["m"], r["i"]))
    with st.container(border=True):
        st.markdown(f"**{esc(r['n'])}** · {esc(r['cust'])}")
        st.caption(("Currently points at a booking that **no longer exists** in Zoho." if not r["ok"] else
                    "Currently points at a booking that still exists.")
                   + (" (It has been re-linked before.)" if r.get("relinked") else ""))
        ck = f"bk_{r['k']}"
        if ck not in ss:
            with st.spinner("Finding this customer's bookings…"):
                try:
                    ss[ck] = z.customer_bookings(r["am"], r["a"])
                except ZohoError as e:
                    st.error(str(e))
                    ss[ck] = []
        books = ss[ck]
        opts = [f"{_fmt_start(b['start'])} · {b['title']} ({b['kind']})" for b in books]
        opts.append("No booking — just open it on the customer's account")
        default = next((n for n, b in enumerate(books) if b["i"] == r["i"]), None)
        pick = st.radio("Point this link at", opts, index=default if default is not None else 0,
                        key=f"rl_pick_{r['k']}")
        if st.button("Save re-link", type="primary", icon=":material/link:", key=f"rl_save_{r['k']}", **FULL):
            n = opts.index(pick)
            m, i = (books[n]["m"], books[n]["i"]) if n < len(books) else (r["am"], r["a"])
            try:
                z.save_relink(r["k"], r["am"], r["a"], m, i,
                              f"The job sheet link sent to {r['n']} was re-linked by {ENG['name']} to: {pick}. "
                              "The subbie's link stays the same.")
                st.success(f"Done — {r['n']}'s link now opens: {pick}. Their link hasn't changed.")
                ss.pop("link_check", None)
                ss.pop("relink", None)
                ss.pop(ck, None)
            except ZohoError as e:
                st.error(f"Couldn't save the re-link: {e}")


def relink_panel():
    with st.expander("Subbie links — check & re-link", icon=":material/link:"):
        st.caption("If a booking is deleted or re-created in Zoho after a subbie link went out, point the link at "
                   "the new booking here. The subbie keeps using exactly the same link.")
        if DEMO:
            st.caption("Not available in demo mode.")
            return
        if st.button("Check links sent in the last 45 days", icon=":material/fact_check:", key="rl_check", **FULL):
            with st.spinner("Checking each link's booking in Zoho…"):
                try:
                    ss.link_check = check_links()
                except ZohoError as e:
                    st.error(str(e))
        rows = ss.get("link_check")
        if rows is not None:
            broken = [r for r in rows if not r["ok"]]
            if not rows:
                st.caption("No live links found (links sent before this update don't show here — paste them below).")
            elif not broken:
                st.success(f"All {len(rows)} live link(s) point at a booking that still exists.")
            for r in broken:
                c1, c2 = st.columns([3, 1], vertical_alignment="center")
                with c1:
                    if "cust" not in r:
                        r["cust"] = _customer_name(zoho_client(), r["am"], r["a"])
                    render_html(f"<div><b>{esc(r['cust'])}</b> · sent to {esc(r['n'])} "
                                f"<span style='color:var(--muted)'>({_fmt_start(r['sent'])})</span><br>"
                                + chip("Booking missing", "warn") + "</div>")
                with c2:
                    if st.button("Re-link", key=f"rl_{r['k']}", icon=":material/link:", **FULL):
                        ss.relink = r
        pasted = st.text_input("…or paste a subbie link to check / re-link it", key="rl_paste",
                               placeholder="https://…streamlit.app/?job=…")
        if pasted and "job=" in pasted:
            tok = urllib.parse.unquote(pasted.split("job=", 1)[1].split("&", 1)[0]).strip()
            payload, err = read_subbie_token(tok)
            if payload is None:
                st.error(err)
            else:
                if err:
                    st.warning(err + " Re-linking won't help — send a new link.")
                if not ss.get("relink") or ss.relink.get("k") != payload.get("k"):
                    cust = link_customer(payload)
                    try:
                        target = zoho_client().relink_for(payload.get("k"))
                    except ZohoError:
                        target = None
                    m, i = (target["m"], target["i"]) if target else (payload["m"], payload["i"])
                    ss.relink = {"k": payload.get("k"), "n": payload.get("n", ""), "m": m, "i": i,
                                 "relinked": bool(target), "am": cust[0] if cust else None,
                                 "a": cust[1] if cust else None}
        if ss.get("relink"):
            relink_editor(ss.relink)


def jobs_screen():
    mode = st.segmented_control("Mode", ["Installs & visits", "Builds"], default=ss.get("home_mode", "Installs & visits"),
                                key="home_mode_t", required=True, label_visibility="collapsed")
    ss.home_mode = mode
    if mode == "Builds":
        return builds_screen()
    if IS_ADMIN:
        relink_panel()
    client = None if DEMO else zoho_client()
    deals_mode = bool(client and client.is_deals)
    c1, c2, c3 = st.columns([1.3, 1, 0.8], vertical_alignment="bottom")
    with c1:
        day = st.date_input("Diary date", value=ss.get("day", date.today()), format="DD/MM/YYYY", key="day_pick")
        ss.day = day
    with c2:
        view = st.segmented_control("Show", ["Day", "Next 7 days"], default=ss.get("view", "Next 7 days"),
                                    key="view_t", required=True)
        ss.view = view
    with c3:
        if st.button("Refresh", icon=":material/refresh:", **FULL):
            fetch_jobs.clear()
            if client:
                client._deals_cache = (0.0, None)
                client._users_until = 0.0
            st.rerun()
    mine = False

    days = [day] if view == "Day" else [day + timedelta(days=i) for i in range(7)]
    jobs, err, warns = [], None, set()
    for d in days:
        if DEMO:
            jobs += demo_jobs(d, ENG["name"])
            continue
        try:
            got, w = fetch_jobs(d.isoformat(), client, ",".join(client.sources), str(id(client)))
            jobs += got
            warns.update(w)
        except ZohoError as e:
            err = str(e)
            break
    if err:
        st.error(f"Couldn't load the diary from Zoho. {err}")
    for w in sorted(warns):
        src = w.split(":", 1)[0]
        if "oauth scope" in w.lower():
            st.warning(f"{src} aren't showing yet — the Zoho connection doesn't have permission to read them. "
                       "Office: log out, open 'Office: Zoho connection' on the login screen and make a new token.")
        else:
            st.warning(f"Part of the diary couldn't be loaded — {w}")

    finished = done_job_ids()

    users = client.users() if client else {}

    def people_of(j):
        names = list(j.get("people") or [])
        eng = j.get("engineer") or {}
        if eng.get("name"):
            names.append(eng["name"])
        for uid in list(j.get("people_ids") or []) + ([str(eng["id"])] if eng.get("id") else []):
            nm = users.get(str(uid), {}).get("name")  # names filled in even if they were missing when the diary loaded
            if nm:
                names.append(nm)
        return [n for n in dict.fromkeys(names) if n]

    def same_person(a, b):
        """'Sam' matches 'Sam Myatt'; 'sam myatt' matches 'Sam Myatt'."""
        ta, tb = a.lower().split(), b.lower().split()
        return bool(ta) and all(t in tb for t in ta)

    everyone = "Everyone"
    staff = {u.get("name") for u in users.values() if u.get("name")} | set(secret("app", "engineer_names", []) or [])
    hosts = sorted({n for j in jobs for n in people_of(j)} | staff, key=str.lower)  # everyone, every day
    me = next((h for h in hosts if same_person(ENG["name"], h)), None)
    if ss.get("host_f_owner") != ENG["name"]:  # new login: always start on the engineer's own bookings
        ss.host_f = me or ENG["name"]
        ss.host_f_owner = ENG["name"]
        ss.pop("host_f_w", None)
    elif ss.host_f == ENG["name"] and me and me != ENG["name"]:
        ss.host_f = me  # their Zoho name has turned up — use the exact spelling
        ss.pop("host_f_w", None)

    with st.container(key="card-diary"):
        if view == "Day":
            head = "Today" if day == date.today() else day.strftime("%A %-d %B")
        else:
            head = f"{day.strftime('%-d %b')} – {days[-1].strftime('%-d %b')}"
        f1, f2 = st.columns([1, 1.2])
        with f1:
            opts = [everyone] + hosts
            if ss.host_f not in opts:
                opts.append(ss.host_f)
            ss.host_f = st.selectbox("Host / attendee", opts, index=opts.index(ss.host_f), key="host_f_w",
                                     help="Shows bookings where this person is the host (organiser) "
                                          "or has been added as a participant.")
        with f2:
            q = st.text_input("Search", key="diary_q", placeholder="Customer or title…")

        shown = jobs
        if ss.host_f != everyone:
            shown = [j for j in shown if any(same_person(ss.host_f, n) for n in people_of(j))]
        if q and q.strip():
            words = q.lower().split()
            shown = [j for j in shown if all(w in " ".join(str(j.get(k) or "") for k in
                                                       ("title", "for_name", "account_name", "consultant")).lower()
                                             for w in words)]
        sub = (f"{len(shown)} of {len(jobs)} bookings" if len(shown) != len(jobs)
               else f"{len(jobs)} booking{'s' if len(jobs) != 1 else ''}")
        if ss.host_f != everyone:
            sub += f" · {ss.host_f}"
        section_header("01", f"{head} — diary", sub)
        if not shown:
            when = "this day" if view == "Day" else "the next 7 days"
            title = (f"No bookings for {ss.host_f} {when}" if ss.host_f != everyone and not (q and q.strip())
                     else "No bookings match")
            tips = ""
            if view == "Day":
                tips += '<li>Try "Next 7 days", or another date</li>'
            if ss.host_f != everyone or (q and q.strip()):
                tips += '<li>Pick "Everyone" (or another name) above, or clear the search</li>'
            tips += '<li>Not booked in Zoho? Use "Job not in the diary" below</li>'
            render_html(f'<div class="pe-empty"><div class="ic">{ICON_CAL}</div>'
                        f'<div class="t">{esc(title)}</div><ol>' + tips + '</ol></div>')
            if view == "Day" and ss.host_f != everyone:
                if st.button(f"Show {'my' if ss.host_f == me or same_person(ENG['name'], ss.host_f) else ss.host_f + chr(39) + 's'} next 7 days",
                             type="primary", icon=":material/date_range:", key="show_week", **FULL):
                    ss.view = "Next 7 days"
                    ss.pop("view_t", None)
                    st.rerun()
        if client and getattr(client, "users_error", "") and not users:
            st.caption(":orange[Couldn't load staff names from Zoho just now, so hosts may be missing — "
                       "tap Refresh in a moment.]")

    last_day = None
    for i, job in enumerate(shown):
        jd = fmt_day(job.get("start"))
        if view != "Day" and jd != last_day:
            render_html(f'<div class="pe-dayhead">{esc(jd)}</div>')
            last_day = jd
        done = job["id"] in finished
        with st.container(key=f"card-job-{'done-' if done else ''}{i}"):
            if job.get("start"):
                t = fmt_time(job["start"]) + (f"–{fmt_time(job['end'])}" if job.get("end") else "")
            else:
                t = "No time set"
            chips = chip(job.get("status") or "Booked", "accent")
            if done:
                chips = chip("Job sheet sent", "good")
            if job.get("module") == "Events":
                chips = chip("Meeting", "accent") if not done else chips
            elif job.get("module") == "Deals" and not done:
                chips = chip(job.get("status") or "Deal", "accent")
            who = job.get("consultant") or ((job.get("engineer") or {}).get("name") if not mine else "")
            if who:
                chips += chip((f"{job.get('booked_label', 'Consultant')}: " if job.get("consultant") else "") + who)
            title = job["title"] or ""
            cust = (job.get("for_name") or job.get("account_name") or "").strip()
            person = (job.get("contact_hint") or "").strip()
            if cust and cust.lower() not in title.lower():
                big, small = cust, title  # company as the heading, meeting title underneath
            else:
                big, small = title or cust, ""
            if person and person.lower() not in (big + " " + small).lower():
                small = f"{small} · Contact: {person}" if small else f"Contact: {person}"
            where = ", ".join(x for x in [(job.get("card_address") or job.get("address") or "").strip(),
                                          (job.get("card_postcode") or job.get("postcode") or "").strip()] if x)
            addr_html = ""
            if where:
                maps = "https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(where)
                addr_html = (f'<a class="job-addr" href="{esc(maps)}" target="_blank" rel="noopener">'
                             f'{ICON_PIN}<span>{esc(where)}</span></a>')
            render_html(f'<div class="job-time">{esc(t)}</div><div class="job-title">{esc(big)}</div>'
                        + (f'<div class="job-cust">{esc(small)}</div>' if small else '')
                        + addr_html + ('' if (small or addr_html) else '<div style="height:8px"></div>')
                        + chips)
            if st.button("Open job sheet" if not done else "Open again", key=f"open_{job['id']}",
                         type="primary" if not done else "secondary", icon=":material/assignment:", **FULL):
                open_job(job)
                st.rerun()
            if IS_ADMIN and job.get("module") in ("Events", "Deals", "Appointments__s", "Demo"):
                subbie_panel(job)

    with st.expander("Job not in the diary?", icon=":material/search:"):
        if not DEMO:
            term = st.text_input("Search Zoho customers and leads", placeholder="Company name…", key="acc_search")
            if term and len(term.strip()) >= 2:
                try:
                    found = zoho_client().search_accounts(term)
                except ZohoError as e:
                    found = []
                    st.error(str(e))
                if not found:
                    st.caption("Nothing found — try one distinctive word, e.g. just \"Lettings\".")
                for a in found:
                    label = (f"{a['kind']}: " if a.get("kind") else "") + a["name"] + (f"  ·  {a['number']}" if a["number"] else "") + (f"  ·  {a['postcode']}" if a["postcode"] else "")
                    if st.button(label, key=f"acc_{a['id']}", **FULL):
                        try:
                            details = (zoho_client().lead_details(a["id"]) if a.get("module") == "Leads"
                                       else zoho_client().account_details(a["id"]))
                        except ZohoError as e:
                            details = ({"record_module": "Leads", "record_id": a["id"]} if a.get("module") == "Leads"
                                       else {"account_id": a["id"]})
                            details["account_name"] = a["name"]
                            ss["flash"] = ("warn", str(e))
                        open_job({"id": f"acc-{a['id']}-{date.today().isoformat()}", "module": "Manual",
                                  "title": "Unscheduled visit", "start": None, "end": None, "status": "",
                                  "hydrated": True, **details})
                        st.rerun()
        else:
            st.caption("Demo mode — Zoho search is switched off.")
        st.markdown("**Start from a quote**")
        qup = st.file_uploader("Quote JSON from the quotation tool", type=["json"], key="quote_start_up")
        if qup is not None and st.button("Create job sheet from this quote", type="primary",
                                         icon=":material/upload_file:", key="quote_start_go", **FULL):
            try:
                fields, summary, company = read_quote(qup.getvalue())
            except (ValueError, UnicodeDecodeError) as e:
                st.error(f"Couldn't read that file: {e}")
            else:
                job = {"id": f"quote-{uuid.uuid4().hex[:8]}", "module": "Manual", "title": f"Installation – {company}",
                       "start": None, "end": None, "status": "", "hydrated": True, "account_name": company}
                if not DEMO and zoho_client() and company:
                    try:  # link to the Zoho customer automatically when the name matches exactly
                        hit = [a for a in zoho_client().search_accounts(company)
                               if a["name"].strip().lower() == company.strip().lower()]
                        if len(hit) >= 1:
                            a = hit[0]
                            job.update(zoho_client().lead_details(a["id"]) if a["module"] == "Leads"
                                       else zoho_client().account_details(a["id"]))
                    except ZohoError:
                        pass
                open_job(job)
                apply_quote(fields, summary, overwrite_customer=not job.get("record_id"))
                st.rerun()
        st.markdown("**Or**")
        if st.button("Start a blank job sheet", icon=":material/note_add:", **FULL):
            open_job({"id": f"blank-{uuid.uuid4().hex[:8]}", "module": "Manual", "title": "Blank job sheet",
                      "start": None, "end": None, "status": "", "hydrated": True})
            st.rerun()

    recent = history(ENG["name"])
    if recent:
        with st.expander(f"My recent job sheets ({len(recent)})", icon=":material/history:"):
            for r in recent[:15]:
                pdf = HISTORY / f"{_safe(r['ref'])}-customer.pdf"
                c1, c2 = st.columns([3, 1], vertical_alignment="center")
                c1.markdown(f"**{esc(r['customer'])}**  \n{esc(r['visit_type'])} · {esc(r['visit_date'])} · `{esc(r['ref'])}`")
                if pdf.exists():
                    c2.download_button("PDF", data=pdf.read_bytes(), file_name=pdf.name, mime="application/pdf",
                                       key=f"dl_{r['ref']}", **FULL)


# =====================================================================
#  JOB SHEET
# =====================================================================
def prepare_photos():
    out = []
    for i, f in enumerate(ss.get("photos_upload") or []):
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(f.getvalue()))).convert("RGB")
            im.thumbnail((1600, 1600))
            b = io.BytesIO()
            im.save(b, "JPEG", quality=82)
            out.append((f"Photo {i + 1} – {f.name}", b.getvalue()))
        except Exception:
            continue
    return out


def problems():
    p = []
    if not (F.get("customer_name") or "").strip():
        p.append("Customer / business name")
    if not F.get("visit_type"):
        p.append("Visit type")
    if not (F.get("work_done") or "").strip():
        p.append("Work carried out / notes")
    if F.get("show_fault") and not F.get("fault_outcome"):
        p.append("Fault outcome")
    if not F.get("cust_unavailable"):
        if not (F.get("cust_sign_name") or "").strip():
            p.append("Customer name (sign-off)")
        if not F.get("sig_customer"):
            p.append("Customer signature")
    if not F.get("sig_engineer"):
        p.append("Engineer signature")
    return p


def sheet_screen():
    job = ss.job
    linked = is_linked(job)
    top1, top2 = st.columns([1, 2.4] if not IS_SUBBIE else [0.001, 1], vertical_alignment="center")
    with top1:
        if not IS_SUBBIE and st.button("Builds" if building() else "My jobs", icon=":material/arrow_back:", **FULL):
            save_draft()
            ss.screen = "jobs"
            st.rerun()
    with top2:
        chips = chip("Stage 1 · Remote build", "accent") if building() else ""
        if job.get("start"):
            chips += chip(f"{fmt_time(job['start'])}–{fmt_time(job.get('end'))}", "accent")
        if F.get("account_number"):
            chips += chip(f"Acc {F['account_number']}")
        chips += chip("Linked to Zoho", "good") if linked else chip("Not linked to a Zoho account" if not DEMO else "Demo job", "warn")
        if not building() and job.get("build"):
            chips += chip("Build loaded", "good")
        render_html(f"<div style='padding-top:6px'>{chips}</div>")

    if job.get("notes"):
        render_html(f'<div class="pe-note"><b>Office notes for this job</b>{esc(job["notes"]).replace(chr(10), "<br>")}</div>')

    if not linked and not DEMO and zoho_client() and not IS_SUBBIE:
        with st.expander("Link this job to a Zoho account", icon=":material/link:", expanded=True):
            st.caption("This booking isn't linked to a customer in Zoho. Find the customer (or lead) so the job "
                       "sheet, notes and emails are saved against it.")
            if job.get("link_info"):
                st.caption(f"What Zoho has on this booking: {job['link_info']}")
            guess = re.split(r"\s[–—-]\s|:", job.get("title") or "")[-1].strip()
            default_term = F.get("customer_name") or job.get("for_name") or guess
            term = st.text_input("Search Zoho customers and leads", value=default_term, key=wkey("link_search"),
                                 placeholder="Company name…")
            if term and len(term.strip()) >= 2:
                try:
                    found = zoho_client().search_accounts(term)
                except ZohoError as e:
                    found = []
                    st.error(str(e))
                if not found:
                    st.caption("Nothing found — try one distinctive word, e.g. just \"Lettings\".")
                for a in found[:10]:
                    label = (f"{a['kind']}: " if a.get("kind") else "") + a["name"] + (f"  ·  {a['number']}" if a["number"] else "") + (f"  ·  {a['postcode']}" if a["postcode"] else "")
                    if st.button(label, key=wkey(f"link_{a['id']}"), icon=":material/add_link:", **FULL):
                        link_account(a["id"], a.get("module", "Accounts"))
                        st.rerun()

    if not F.get("_quote_loaded") and not IS_SUBBIE:
        with st.expander("Load details from the quote (JSON)", icon=":material/upload_file:"):
            st.caption("Upload the quote saved from the quotation tool — it fills in the handsets, software, "
                       "broadband package and router that were sold. Bank details in the file are ignored.")
            up = st.file_uploader("Quote JSON", type=["json"], key=wkey("quote_up"), label_visibility="collapsed")
            if up is not None:
                try:
                    fields, summary, _co = read_quote(up.getvalue())
                    apply_quote(fields, summary, overwrite_customer=False)
                    ss["flash"] = ("info", "Quote loaded — kit, software and broadband filled in. Check them on site.")
                    st.rerun()
                except (ValueError, UnicodeDecodeError) as e:
                    st.error(f"Couldn't read that file: {e}")

    # ---------------- 01 customer
    with st.container(key="card-s1"):
        section_header("01", "Customer & build details" if building() else "Customer & visit details",
                       "Pulled from Zoho — correct anything that's changed")
        c1, c2 = st.columns([2, 1])
        with c1:
            txt("customer_name", "Customer / business name")
        with c2:
            txt("job_no", "Build ref" if building() else "Job / order no.")
        c1, c2 = st.columns([2, 1])
        with c1:
            txt("address", "Installation address")
        with c2:
            txt("postcode", "Postcode")
        c1, c2 = st.columns(2)
        with c1:
            txt("contact_name", "Site contact")
        with c2:
            txt("contact_phone", "Contact number")
        c1, c2 = st.columns(2)
        with c1:
            txt("contact_email", "Email address", placeholder="Customer copy is sent here")
        with c2:
            vd = st.date_input("Build date" if building() else "Visit date", value=date.fromisoformat(F["visit_date"]),
                               format="DD/MM/YYYY", key=wkey("visit_date"))
            F["visit_date"] = vd.isoformat()
        if building():
            brand_picker()
            multi("covered", "What's being built?", COVER_OPTIONS)
        else:
            c1, c2 = st.columns(2)
            with c1:
                tm("arrival", "Arrival time")
            with c2:
                tm("finish", "Finish time")
            with st.container(horizontal=True, gap="small"):
                st.button("Arrived now", key="arr_now", on_click=set_now, args=("arrival",),
                          icon=":material/login:", width="stretch")
                st.button("Finished now", key="fin_now", on_click=set_now, args=("finish",),
                          icon=":material/logout:", width="stretch")
    if building():
        return build_sheet_rest()
    if job.get("build"):
        built_panel(job["build"])

    # ---------------- 02 work
    with st.container(key="card-s2"):
        section_header("02", "Visit type & work carried out")
        vt = pick("visit_type", "Visit type", VISIT_TYPES, allow_new=False, placeholder="Choose…")
        F["show_fault"] = vt in FAULT_TYPES
        multi("covered", "What did this visit involve?", COVER_OPTIONS)
        if F["show_fault"]:
            area("fault_reported", "Fault reported", placeholder="What the customer / office reported", height=80, save=True)
            c1, c2 = st.columns(2)
            with c1:
                pick("fault_category", "Fault category", FAULT_CATEGORIES)
            with c2:
                pick("root_cause", "Cause found", ROOT_CAUSES)
            one("fault_outcome", "Outcome", FAULT_OUTCOMES)
            txt("parts_used", "Parts / equipment used or swapped", placeholder="e.g. replaced T54W handset, PSU")
        area("work_done", "Work carried out / engineer notes",
             placeholder="What you did on site — the office and customer will see this", save=True)
        one("billable", "Billing", BILLING)

    covered = F.get("covered") or []
    n = 3
    # ---------------- 03 phones
    if "Phone system" in covered:
        phones_card(n)
        n += 1

    # ---------------- 04 broadband (one card per line / site)
    if "Broadband & network" in covered:
        count = max(1, int(F.get("bb_count") or 1))
        for i in range(count):
            broadband_line(i, count, n)
        if st.button("Add another broadband line", icon=":material/add:", key=wkey("bb_add"), **FULL):
            F["bb_count"] = count + 1
            st.rerun()
        n += 1

    # ---------------- testing & sign-off
    with st.container(key="card-s5"):
        section_header(f"{n:02d}", "Testing, handover & sign-off")
        if "Phone system" in covered:
            multi("calls_tested", "Phone calls tested", CALL_TESTS)
            if F.get("visit_type") == "New installation":
                multi("training", "Training given", TRAINING)
        c1, c2 = st.columns(2)
        if "Broadband & network" in covered:
            with c1:
                one("bb_tested", "Broadband / Wi-Fi tested", ["Yes", "No"])
            with c2:
                one("shown_system", "Customer shown how to use system", ["Yes", "No"])
        else:
            with c1:
                one("shown_system", "Customer shown how to use system", ["Yes", "No"])
        one("followup_needed", "Follow-up visit needed?", ["Yes", "No"])
        area("outstanding", "Outstanding items / issues", placeholder="Anything left to do, ordered, or waiting on", height=80, save=True)
        st.file_uploader("Site photos (optional)", type=["jpg", "jpeg", "png", "heic", "webp"],
                         accept_multiple_files=True, key="photos_upload",
                         help="On a phone this opens the camera. Photos go on the PDF and onto the Zoho account.")
        st.divider()
        txt("cust_sign_name", "Customer name (printed)")
        chk("cust_unavailable", "Customer not available to sign")
        if F.get("cust_unavailable"):
            pick("unavailable_reason", "Reason", UNAVAILABLE_REASONS)
        else:
            signature("sig_customer", "Customer signature")
        signature("sig_engineer", f"Engineer signature — {ENG['name']}")

    # ---------------- send & sync
    with st.container(key="card-s6"):
        section_header(f"{n + 1:02d}", "Send & sync", "Check what happens when you press the button")
        brand_picker()
        has_email = bool(re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+$", (F.get("contact_email") or "").strip()))
        chk("email_customer", f"Email the customer a copy ({F.get('contact_email') or 'no email on file'})",
            disabled=not has_email)
        if "Broadband & network" in covered and any(l.get("wifi_pw") or l.get("guest_pw") for l in bb_lines(F)):
            chk("include_pw_customer", "Include Wi-Fi passwords on the customer's copy",
                help="The office copy and the Zoho copy never show Wi-Fi passwords.")
        if IS_SUBBIE:
            F["email_office"], F["save_zoho"], F["mark_complete"] = True, True, True
            st.caption("The completed job sheet goes straight to the office.")
        else:
            chk("email_office", f"Email the office ({B()['office_email'] or 'not set up'})",
                disabled=not B()["office_email"])
        if (F.get("email_customer") or F.get("email_office")) and not IS_SUBBIE:
            st.caption(f"Emails are sent from **{B()['send_from']}** through Zoho.")
            if not linked:
                st.caption(":orange[This job isn't linked to a Zoho account, so Zoho can't send it"
                           + (" — it will go via the backup email instead.]" if secret("smtp") else ".]"))
        if not IS_SUBBIE:
            chk("save_zoho", "Save PDF + notes to the customer's Zoho account", disabled=not linked)
        appt = job.get("module") not in ("Demo", "Manual") and not DEMO
        if appt and ZohoClient.can_mark_complete_job(job) and not IS_SUBBIE:
            chk("mark_complete", "Mark the Zoho appointment as completed")

        issues = problems()
        if issues:
            render_html("<div style='margin:6px 0 4px;color:var(--muted);font-size:.8rem'>Still needed:</div>"
                        + "".join(chip(i, "warn") for i in issues))
        c1, c2 = st.columns([1, 1.6])
        with c1:
            st.download_button("Preview PDF", data=lambda: build_pdf(_pdf_fields(), B(), "customer", prepare_photos()),
                               file_name=f"{F.get('job_no')}-preview.pdf", mime="application/pdf",
                               icon=":material/visibility:", on_click="ignore", **FULL)
        with c2:
            if st.button("Complete & sync job", type="primary", icon=":material/cloud_upload:",
                         disabled=bool(issues), **FULL):
                do_sync()
                st.rerun()

    save_draft()


def extensions_editor():
    """Who's on which extension / DDI / handset — filled in at the build, checked at the install."""
    if "_ext_seed" not in F:
        F["_ext_seed"] = [dict(r) for r in (F.get("extensions") or [])]
    seed = F["_ext_seed"] or [{c: "" for c in EXT_COLS}]
    st.markdown("**Extension list**")
    st.caption("One row per user. Tap a cell to edit; use the + at the bottom to add rows.")
    df = pd.DataFrame(seed, columns=EXT_COLS).fillna("").astype(str)
    out = st.data_editor(
        df, key=wkey(f"ext_{F.get('_ext_v', 0)}"), num_rows="dynamic", hide_index=True, width="stretch",
        column_config={c: st.column_config.TextColumn(c) for c in EXT_COLS})
    F["extensions"] = [{c: str(r.get(c) or "").strip() for c in EXT_COLS} for r in out.to_dict("records")
                       if any(str(r.get(c) or "").strip() for c in EXT_COLS)]
    users = int(F.get("users_number") or 0)
    if building() and users and len(F["extensions"]) < users:
        if st.button(f"Add rows for all {users} users", icon=":material/playlist_add:", key=wkey("ext_fill")):
            rows = list(F["extensions"])
            start = 201
            used = {r.get("Extension") for r in rows}
            while len(rows) < users:
                while str(start) in used:
                    start += 1
                rows.append({"Name": "", "Extension": str(start), "DDI": "", "Handset": "", "MAC": ""})
                used.add(str(start))
            F["extensions"] = F["_ext_seed"] = rows
            F["_ext_v"] = int(F.get("_ext_v", 0)) + 1
            st.rerun()


def brand_picker():
    """'Send as' — which company the PDF, thank-you card and emails are branded as."""
    if F.get("brand") not in BRANDS:
        F["brand"] = BRAND_NAMES[0]
    if IS_SUBBIE or len(BRANDS) < 2:
        return
    F["brand"] = st.segmented_control("Send as", BRAND_NAMES, default=F["brand"], key=wkey("brand"), required=True)
    b = B()
    st.caption(f"Branded as **{b['name']}** · emails from {b['send_from']} · customer contact {b['support_email']} / {b['phone']}")


def phones_card(n):
    with st.container(key="card-s3"):
        section_header(f"{n:02d}", "Phone system & handsets")
        one("platform", "Phone system / platform", PLATFORMS)
        one("handset_models", "Handset make / model", HANDSET_MAKES)
        if F.get("handset_models") == "Other":
            txt("handset_make_other", "Other make / model", placeholder="e.g. Poly VVX 350")
        c1, c2 = st.columns(2)
        with c1:
            num("handsets_required", "Handsets to install" if building() else "Handsets required")
        with c2:
            if building():
                num("handsets_provisioned", "Handsets provisioned")
            else:
                num("handsets_installed", "Handsets installed")
        req, inst = F.get("handsets_required") or 0, F.get("handsets_installed") or 0
        if building():
            inst = 0
        if req and inst and inst < req:  # only once an installed figure has been entered
            st.caption(f":orange[{req - inst} fewer handset{'s' if req - inst != 1 else ''} installed than required — "
                       "add the reason under Outstanding items.]")
        multi("handset_types", "Handset type(s)", HANDSET_TYPES)
        txt("handset_other", "Other handset type", placeholder="Optional")
        one("software_included", "Software included?", ["Yes", "No"])
        if F.get("software_included") == "Yes":
            software_picker()
        c1, c2 = st.columns(2)
        with c1:
            num("users_number", "Number of users")
        with c2:
            num("users_configured", "Users configured")
        txt("ddi_range", "Extensions / DDI range", placeholder="e.g. 201–206 / 01743 123450–59")
        multi("features", "Features configured", FEATURES)
        txt("features_other", "Other features", placeholder="Optional")
        if building():
            c1, c2 = st.columns([1.3, 1])
            with c1:
                one("porting", "Number porting", PORTING)
            with c2:
                if F.get("porting") in ("Port date confirmed", "Ported"):
                    pd_cur = F.get("port_date")
                    v = st.date_input("Port date", value=date.fromisoformat(pd_cur) if pd_cur else None,
                                      format="DD/MM/YYYY", key=wkey("port_date"))
                    F["port_date"] = v.isoformat() if v else ""
        extensions_editor()
        area("serials", "Other equipment serials / MAC addresses", placeholder="One per line (optional)", height=80)


# =====================================================================
#  STAGE 1 — REMOTE BUILD SHEET
# =====================================================================
def build_problems():
    p = []
    if not (F.get("customer_name") or "").strip():
        p.append("Customer / business name")
    if not F.get("covered"):
        p.append("What's being built")
    if not DEMO and not is_linked(ss.job):
        p.append("Link to a Zoho customer")
    return p


def build_sheet_rest():
    covered = F.get("covered") or []
    n = 2
    if "Phone system" in covered:
        phones_card(n)
        n += 1
    if "Broadband & network" in covered:
        count = max(1, int(F.get("bb_count") or 1))
        for i in range(count):
            broadband_line(i, count, n)
        if st.button("Add another broadband line", icon=":material/add:", key=wkey("bb_add"), **FULL):
            F["bb_count"] = count + 1
            st.rerun()
        n += 1

    with st.container(key="card-s5"):
        section_header(f"{n:02d}", "Build checklist & notes for the installer")
        multi("build_checks", "Done in the build", BUILD_CHECKS)
        area("work_done", "Build notes / anything the installer needs to know",
             placeholder="e.g. Reception DECT base goes in the comms cupboard; port due 12th; "
                         "customer wants hunt group 1 to ring 3 phones first", save=True)
        one("build_ready", "Ready for the install?", ["Yes", "Not yet"])
        if F.get("build_ready") == "Not yet":
            st.caption(":orange[You can still complete the build to save it — the install sheet will show it's not ready.]")

    with st.container(key="card-s6"):
        section_header(f"{n + 1:02d}", "Complete build", "Saved to the customer's Zoho account for the installer")
        linked = is_linked(ss.job)
        rmod, _rid = job_record(ss.job)
        st.markdown(
            "When you press **Complete build**:\n"
            "- the build (kit, extension list, broadband and Wi-Fi details) is saved to the customer's Zoho account\n"
            "- an internal *System Build Sheet* PDF and a note are added to the account (no passwords in the note or PDF)\n"
            + (f"- **{BUILD_FIELD.replace('_', ' ')}** is stamped with today's date on the account, ready for a Zoho workflow\n"
               if rmod == "Accounts" else "")
            + "- whoever opens the install job for this customer — engineer or subbie — gets it all filled in")
        if not linked and not DEMO:
            st.caption(":orange[Link this build to the Zoho customer first (top of the page).]")
        issues = build_problems()
        if issues:
            render_html("<div style='margin:6px 0 4px;color:var(--muted);font-size:.8rem'>Still needed:</div>"
                        + "".join(chip(i, "warn") for i in issues))
        c1, c2 = st.columns([1, 1.6])
        with c1:
            st.download_button("Preview build sheet", data=lambda: build_pdf(_pdf_fields(), B(), "build"),
                               file_name=f"{F.get('job_no')}-build-preview.pdf", mime="application/pdf",
                               icon=":material/visibility:", on_click="ignore", **FULL)
        with c2:
            if st.button("Complete build", type="primary", icon=":material/task_alt:", disabled=bool(issues), **FULL):
                do_build()
                st.rerun()
    save_draft()


def built_panel(b):
    """Stage 2: read-only summary of what was built, for the installer on site."""
    meta, bf = b.get("_meta") or {}, b.get("F") or {}
    when = ""
    try:
        when = datetime.fromisoformat(meta.get("built_at")).strftime("%d/%m/%Y %H:%M")
    except Exception:
        pass
    with st.container(key="card-built"):
        section_header("✓", "What's been built",
                       f"Built by {meta.get('built_by') or '—'}{' · ' + when if when else ''} · {bf.get('job_no') or ''}")
        st.caption("The sheet below is already filled in from the build — check it on site and update anything that's changed.")
        facts = []
        cov = bf.get("covered") or []
        if "Phone system" in cov:
            hm = bf.get("handset_models") or "—"
            facts.append(f"**Phones:** {bf.get('platform') or '—'} · {bf.get('handsets_required') or 0} × {hm} handsets"
                         + (f" · {bf.get('handsets_provisioned')} provisioned" if bf.get("handsets_provisioned") else ""))
            if bf.get("software_name"):
                facts.append(f"**Software:** {bf['software_name']}")
            if bf.get("porting"):
                pdt = ""
                if bf.get("port_date"):
                    try:
                        pdt = " — " + date.fromisoformat(bf["port_date"]).strftime("%d/%m/%Y")
                    except ValueError:
                        pdt = " — " + bf["port_date"]
                facts.append(f"**Number porting:** {bf['porting']}{pdt}")
        if bf.get("build_checks"):
            facts.append("**Done in the build:** " + ", ".join(bf["build_checks"]))
        if bf.get("build_ready") == "Not yet":
            facts.append(":orange[**The build was marked as not ready for install** — check the notes / with the office.]")
        st.markdown("  \n".join(facts) or "—")
        if (bf.get("work_done") or "").strip():
            render_html(f'<div class="pe-note"><b>Notes from the build</b>{esc(bf["work_done"]).replace(chr(10), "<br>")}</div>')
        if bf.get("extensions"):
            with st.expander(f"Extension list ({len(bf['extensions'])})", icon=":material/dialpad:"):
                st.dataframe(pd.DataFrame(bf["extensions"], columns=EXT_COLS), hide_index=True, width="stretch")
        lines = []
        for i in range(max(1, int(bf.get("bb_count") or 1))):
            sx = bb_sx(i)
            if bf.get("ssid" + sx) or bf.get("wifi_pw" + sx) or bf.get("router" + sx):
                lines.append((i, sx))
        if "Broadband & network" in cov and lines:
            with st.expander("Router & Wi-Fi details", icon=":material/wifi:"):
                for i, sx in lines:
                    head = f"Line {i + 1}" + (f" — {bf.get('bb_site' + sx)}" if bf.get("bb_site" + sx) else "")
                    if len(lines) > 1:
                        st.markdown(f"**{esc(head)}**")
                    st.markdown(f"Router: {bf.get('router' + sx) or '—'}  ·  Serial: {bf.get('router_serial' + sx) or '—'}  \n"
                                f"Package: {bf.get('package' + sx) or '—'}")
                    c1, c2 = st.columns(2)
                    with c1:
                        st.caption("Wi-Fi name (SSID)")
                        st.code(bf.get("ssid" + sx) or "—", language=None)
                    with c2:
                        st.caption("Wi-Fi password")
                        st.code(bf.get("wifi_pw" + sx) or "—", language=None)
                    if bf.get("guest_wifi" + sx) == "Yes":
                        c1, c2 = st.columns(2)
                        with c1:
                            st.caption("Guest SSID")
                            st.code(bf.get("guest_ssid" + sx) or "—", language=None)
                        with c2:
                            st.caption("Guest password")
                            st.code(bf.get("guest_pw" + sx) or "—", language=None)


def build_note_text(d):
    lines = [f"System build {d.get('job_no')} — completed by {d.get('engineer')} on {d.get('visit_date_display')}" + _brand_tag(d),
             "Stage 1 (remote build). Ready for install: " + (d.get("build_ready") or "not stated")]
    cov = d.get("covered") or []
    if "Phone system" in cov:
        lines += ["", f"Phones: {d.get('platform') or '-'} | {d.get('handsets_required') or 0} x {d.get('handset_models') or '-'} "
                      f"handsets ({d.get('handsets_provisioned') or 0} provisioned) | users {d.get('users_configured') or 0}/"
                      f"{d.get('users_number') or 0} | DDI {d.get('ddi_range') or '-'}"]
        if d.get("software_name"):
            lines.append(f"Software: {d['software_name']}")
        if d.get("features"):
            lines.append("Features: " + ", ".join(d["features"]))
        if d.get("porting"):
            lines.append(f"Number porting: {d['porting']}" + (f" ({d['port_date']})" if d.get("port_date") else ""))
        exts = d.get("extensions") or []
        if exts:
            lines += ["", f"Extensions ({len(exts)}):"]
            lines += [" | ".join(x for x in [e.get("Extension"), e.get("Name"), e.get("DDI"), e.get("Handset")] if x)
                      for e in exts]
    if "Broadband & network" in cov:
        for b in d.get("bb_lines") or []:
            lines += [f"Broadband line {b.get('line_no')}{' (' + b['bb_site'] + ')' if b.get('bb_site') else ''}: "
                      f"{b.get('package') or b.get('bb_type') or '-'} | router {b.get('router') or '-'} SN {b.get('router_serial') or '-'} | "
                      f"SSID {b.get('ssid') or '-'} (password in the build file for the installer, not stored here)"]
    if d.get("build_checks"):
        lines += ["", "Done in the build: " + ", ".join(d["build_checks"])]
    lines += ["", "Notes for the installer:", d.get("work_done") or "-"]
    return "\n".join(lines)


def do_build():
    d = _pdf_fields()
    job = ss.job
    rmod, rid = job_record(job)
    steps = []
    ref = d.get("job_no") or f"BLD-{uuid.uuid4().hex[:6].upper()}"
    safe_cust = _safe(d.get("customer_name") or "customer")[:40]
    with st.status("Completing build…", expanded=True) as status:
        st.write("Building the build sheet…")
        pdf = build_pdf(d, B(), "build")
        payload = build_payload()
        blob = json.dumps(payload, indent=1, default=str).encode()
        json_name = f"SYC-BUILD-{_safe(ref)}.json"
        pdf_name = f"{ref}_{safe_cust}_build-sheet.pdf"
        today = datetime.now(UK).date().isoformat()

        if DEMO or job.get("module") == "Demo":
            steps.append(("Saved to Zoho", None, "Demo mode — saved in the app only"))
        elif not rid:
            steps.append(("Saved to Zoho", False, "Not linked to a Zoho customer"))
        else:
            z = zoho_client()
            st.write("Saving the build to Zoho…")
            try:
                z.attach_file(rid, json_name, blob, "application/json", module=rmod)
                z.attach_file(rid, pdf_name, pdf, module=rmod)
                z.add_note(rid, f"System build {ref} – {d.get('engineer')}", build_note_text(d), module=rmod)
                steps.append(("Saved to Zoho", True, f"Build file, build sheet PDF and note added to {d.get('customer_name')}"))
            except ZohoError as e:
                steps.append(("Saved to Zoho", False, str(e)))
            if rmod == "Accounts":
                label = f"{BUILD_FIELD.replace('_', ' ')} stamped"
                try:
                    z.update_record("Accounts", rid, {BUILD_FIELD: today})
                    try:  # Zoho can quietly ignore a field that doesn't exist — check it really landed
                        got = str(z._req("GET", f"Accounts/{rid}", params={"fields": BUILD_FIELD})
                                  .get("data", [{}])[0].get(BUILD_FIELD) or "")
                    except ZohoError as e2:
                        got = ""
                        if BUILD_FIELD not in str(e2) and "INVALID" not in str(e2):
                            got = today  # couldn't check; assume the update worked
                    if not got.startswith(today):
                        raise ZohoError(f"INVALID_DATA: {BUILD_FIELD} not found on Accounts")
                    steps.append((label, True, f"Set to {date.today():%d/%m/%Y} on the account"))
                except ZohoError as e:
                    msg = str(e)
                    if "INVALID_DATA" in msg or BUILD_FIELD in msg or "not found" in msg.lower():
                        steps.append((label, None, f"Skipped — add a Date field called '{BUILD_FIELD.replace('_', ' ')}' "
                                                   f"(API name {BUILD_FIELD}) to Accounts in Zoho and it'll be stamped "
                                                   "automatically from the next build."))
                    else:
                        steps.append((label, False, msg))
            else:
                steps.append(("Build Completed stamped", None, "Skipped — this customer is still a Lead in Zoho"))

        # local copy (always — demo mode reads it back for the install)
        try:
            key = rid or job.get("account_id") or job["id"]
            (BUILDS / f"{_safe(key)}.json").write_bytes(blob)
            (HISTORY / f"{_safe(ref)}.json").write_text(json.dumps({
                "ref": ref, "job_id": job["id"], "kind": "build", "customer": d.get("customer_name"),
                "account_id": rid, "record_module": rmod, "engineer": ENG["name"], "visit_type": "System build",
                "visit_date": F.get("visit_date"), "synced_at": datetime.now(UK).isoformat(), "steps": steps}, default=str))
            (HISTORY / f"{_safe(ref)}-customer.pdf").write_bytes(pdf)
            draft_path(job).unlink(missing_ok=True)
        except OSError:
            pass
        failed = any(x[1] is False for x in steps)
        status.update(label="Finished with some problems" if failed else "Build complete",
                      state="error" if failed else "complete")
    ss.result = {"kind": "build", "ref": ref, "steps": steps, "build_pdf": pdf, "fname": pdf_name,
                 "customer": d.get("customer_name")}
    ss.screen = "done"


# =====================================================================
#  BUILDS TAB (office / internal engineers)
# =====================================================================
@st.cache_data(ttl=120, show_spinner=False)
def _recent_builds(_client, field, conn=""):
    return _client.recent_builds(field)


def _customer_details(a):
    try:
        return (zoho_client().lead_details(a["id"]) if a.get("module") == "Leads"
                else zoho_client().account_details(a["id"]))
    except ZohoError as e:
        ss["flash"] = ("warn", str(e))
        d = ({"record_module": "Leads", "record_id": a["id"]} if a.get("module") == "Leads"
             else {"record_module": "Accounts", "record_id": a["id"], "account_id": a["id"]})
        d["account_name"] = a["name"]
        return d


def builds_screen():
    with st.container(key="card-builds"):
        section_header("1", "Start a build", "Stage 1 — build the system remotely before the install is booked")
        if DEMO:
            st.caption("Demo mode — pick a demo customer.")
            for j in demo_jobs(date.today(), ENG["name"]):
                if st.button(f"{j['account_name']}  ·  {j['account_number']}", key=f"bd_{j['account_id']}", **FULL):
                    open_build({k: j[k] for k in ("account_id", "account_name", "account_number", "address", "postcode",
                                                  "contact_name", "contact_phone", "contact_email")} | {"_module": "Demo"})
                    st.rerun()
        else:
            term = st.text_input("Search Zoho customers and leads", placeholder="Company name…", key="build_search")
            if term and len(term.strip()) >= 2:
                try:
                    found = zoho_client().search_accounts(term)
                except ZohoError as e:
                    found = []
                    st.error(str(e))
                if not found:
                    st.caption("Nothing found — try one distinctive word.")
                for a in found:
                    label = (f"{a['kind']}: " if a.get("kind") else "") + a["name"] + (f"  ·  {a['number']}" if a["number"] else "") + (f"  ·  {a['postcode']}" if a["postcode"] else "")
                    if st.button(label, key=f"bacc_{a['id']}", icon=":material/construction:", **FULL):
                        open_build(_customer_details(a))
                        st.rerun()
        st.markdown("**Or start from the quote**")
        st.caption("Upload the quote JSON from the quotation tool — the kit, software and broadband fill in, "
                   "and it links to the Zoho customer with the same name. Bank details in the file are ignored.")
        qup = st.file_uploader("Quote JSON", type=["json"], key="build_quote_up", label_visibility="collapsed")
        if qup is not None and st.button("Start the build from this quote", type="primary",
                                         icon=":material/upload_file:", key="build_quote_go", **FULL):
            try:
                fields, summary, company = read_quote(qup.getvalue())
            except (ValueError, UnicodeDecodeError) as e:
                st.error(f"Couldn't read that file: {e}")
            else:
                details = {"account_name": company}
                if not DEMO and company:
                    try:
                        hit = [a for a in zoho_client().search_accounts(company)
                               if a["name"].strip().lower() == company.strip().lower()]
                        if hit:
                            details = _customer_details(hit[0])
                    except ZohoError:
                        pass
                open_build(details)
                apply_quote(fields, summary, overwrite_customer=not ss.job.get("record_id"))
                F["visit_type"], F["covered"] = "New installation", list(COVER_OPTIONS)
                st.rerun()

    # recent builds
    rows, err = [], ""
    if not DEMO:
        try:
            rows = _recent_builds(zoho_client(), BUILD_FIELD, str(id(zoho_client())))
        except ZohoError as e:
            err = str(e)
    seen = {r["id"] for r in rows}
    for p in sorted(HISTORY.glob("*.json"), reverse=True):  # builds done in this app that Zoho can't list yet
        try:
            rec = json.loads(p.read_text())
        except Exception:
            continue
        if rec.get("kind") != "build" or (rec.get("account_id") and rec["account_id"] in seen):
            continue
        if rec.get("visit_date", "") < (date.today() - timedelta(days=60)).isoformat():
            continue
        seen.add(rec.get("account_id"))
        rows.append({"id": rec.get("account_id"), "name": rec.get("customer"), "number": "", "postcode": "",
                     "built": rec.get("visit_date"), "by": rec.get("engineer"), "local": True,
                     "module": rec.get("record_module") or "Accounts", "ref": rec.get("ref")})
    with st.container(key="card-recent-builds"):
        section_header("2", "Built — ready to install", "Open the install job from the diary as normal; the build loads itself")
        if err:
            st.caption(f":orange[Couldn't list builds from Zoho — add the Date field '{BUILD_FIELD.replace('_', ' ')}' "
                       f"(API name {BUILD_FIELD}) to Accounts. Builds done in this app still show below.]")
        if not rows:
            st.caption("No builds yet.")
        for r in rows[:30]:
            built = r.get("built") or ""
            try:
                built = date.fromisoformat(built[:10]).strftime("%d/%m/%Y")
            except ValueError:
                pass
            c1, c2 = st.columns([3, 1], vertical_alignment="center")
            with c1:
                render_html(f"<div><b>{esc(r.get('name') or '—')}</b>"
                            + (f" <span style='color:var(--muted)'>· {esc(r['number'])}</span>" if r.get("number") else "")
                            + "<br>" + chip(f"Build completed {built}", "good") + chip("Ready to install", "accent")
                            + (chip(f"by {r['by']}") if r.get("by") else "") + "</div>")
            with c2:
                if r.get("id") and st.button("Open build", key=f"ob_{r['id']}", icon=":material/edit:", **FULL):
                    if DEMO or str(r["id"]).startswith("demo"):
                        dj = next((j for j in demo_jobs(date.today(), ENG["name"]) if j["account_id"] == r["id"]), {})
                        open_build({k: dj.get(k) for k in ("account_id", "account_name", "account_number", "address",
                                                           "postcode", "contact_name", "contact_phone", "contact_email")}
                                   | {"_module": "Demo"})
                    else:
                        open_build(_customer_details({"id": r["id"], "name": r.get("name"),
                                                      "module": r.get("module", "Accounts")}))
                    st.rerun()


def link_account(account_id, module="Accounts"):
    """Attach an unlinked job to a Zoho account (or lead) and fill any empty customer boxes from it."""
    try:
        details = (zoho_client().lead_details(account_id) if module == "Leads"
                   else zoho_client().account_details(account_id))
    except ZohoError as e:
        ss["flash"] = ("warn", f"Couldn't load that account: {e}")
        return
    ss.job.update(details)
    fill = {"customer_name": "account_name", "account_number": "account_number", "address": "address",
            "postcode": "postcode", "contact_name": "contact_name", "contact_phone": "contact_phone",
            "contact_email": "contact_email", "cust_sign_name": "contact_name"}
    for fk, dk in fill.items():
        if details.get(dk) and not (F.get(fk) or "").strip():
            F[fk] = details[dk]
            ss.pop(wkey(fk), None)
    if details.get("account_name"):
        F["customer_name"] = details["account_name"]
        ss.pop(wkey("customer_name"), None)
    ss.nonce = uuid.uuid4().hex[:6]  # redraw every box from the updated sheet
    ss["flash"] = ("info", f"Linked to {details.get('account_name', 'the account')} in Zoho.")


def _pdf_fields():
    d = dict(F)
    if IS_SUBBIE:
        d["subbie_by"] = ENG.get("assigned_by", "")
    try:
        d["visit_date_display"] = date.fromisoformat(F["visit_date"]).strftime("%d/%m/%Y")
    except Exception:
        d["visit_date_display"] = F.get("visit_date", "")
    if F.get("cust_unavailable"):
        d["cust_sign_name"] = F.get("cust_sign_name") or "—"
    hm = F.get("handset_models")
    if isinstance(hm, list):  # sheets saved before the make buttons existed
        hm = ", ".join(hm)
    if hm == "Other" and (F.get("handset_make_other") or "").strip():
        hm = f"Other – {F['handset_make_other'].strip()}"
    d["handset_models"] = hm or ""
    d["bb_lines"] = bb_lines(F)
    return d


# =====================================================================
#  SYNC: Zoho + email + local record
# =====================================================================
def _brand_tag(d):
    return f" — branded as {d['brand']}" if d.get("brand") and d["brand"] != BRAND_NAMES[0] else ""


def note_text(d):
    lines = [f"Job sheet {d.get('job_no')} — {d.get('visit_type')}" + _brand_tag(d),
             f"Engineer: {d.get('engineer')}   Date: {d.get('visit_date_display')}   "
             f"Time on site: {d.get('arrival') or '?'}–{d.get('finish') or '?'}",
             f"Site contact: {d.get('contact_name') or '-'} {d.get('contact_phone') or ''}"]
    if d.get("subbie_by") is not None:
        lines.insert(2, f"Completed by SUBCONTRACTOR {d.get('engineer')} (sent to them by {d.get('subbie_by') or 'the office'})")
    if d.get("show_fault"):
        lines += ["", f"Fault reported: {d.get('fault_reported') or '-'}",
                  f"Category: {d.get('fault_category') or '-'}   Cause: {d.get('root_cause') or '-'}",
                  f"Outcome: {d.get('fault_outcome') or '-'}   Parts: {d.get('parts_used') or '-'}"]
    lines += ["", "Work carried out:", d.get("work_done") or "-"]
    cov = d.get("covered") or []
    if "Phone system" in cov:
        lines += ["", f"Phones: {d.get('platform') or '-'} | handsets {d.get('handsets_installed') or 0}/"
                      f"{d.get('handsets_required') or 0} ({d.get('handset_models') or '-'}) | "
                      f"users {d.get('users_configured') or 0}/{d.get('users_number') or 0} | DDI {d.get('ddi_range') or '-'}"]
        if d.get("features"):
            lines.append("Features: " + ", ".join(d["features"]))
        if d.get("extensions"):
            lines.append(f"Extension list: {len(d['extensions'])} users (on the PDF)")
        if d.get("training"):
            lines.append("Training given: " + ", ".join(d["training"]))
    if "Broadband & network" in cov:
        bls = d.get("bb_lines") or [d]
        for b in bls:
            label = "Broadband" if len(bls) == 1 else f"Broadband line {b.get('line_no')}" + (f" ({b['bb_site']})" if b.get("bb_site") else "")
            lines += [f"{label}: {b.get('bb_type') or '-'} {b.get('provider') or ''} {b.get('package') or ''} | "
                      f"measured {b.get('meas_down') or '?'}/{b.get('meas_up') or '?'} Mbps | router {b.get('router') or '-'} "
                      f"SN {b.get('router_serial') or '-'} | SSID {b.get('ssid') or '-'} (password not stored here)"]
    lines += ["", f"Outstanding: {d.get('outstanding') or 'None'}",
              f"Follow-up needed: {d.get('followup_needed') or '-'}   Billing: {d.get('billable') or '-'}",
              "Signed by customer: " + ("NOT SIGNED – " + (d.get("unavailable_reason") or "")
                                        if d.get("cust_unavailable") else (d.get("cust_sign_name") or "-"))]
    return "\n".join(lines)


@st.cache_data(ttl=3600, show_spinner=False)
def _zoho_from_addresses(_client):
    return _client.from_addresses()


def sender_options():
    """(list of {email,user_name,type}, error). Zoho's list, narrowed to [email] allowed_from if set."""
    allowed = [a.lower() for a in (secret("email", "allowed_from", []) or [])]
    err, addrs = None, []
    if not DEMO and zoho_client():
        try:
            addrs = _zoho_from_addresses(zoho_client())
        except ZohoError as e:
            err = str(e)
    if allowed:
        if addrs:
            addrs = [a for a in addrs if a["email"].lower() in allowed]
        else:  # token can't list addresses: trust the configured list (organisation emails)
            addrs = [{"email": a, "user_name": BRAND["name"], "type": "org_email"} for a in allowed]
    if not addrs and secret("smtp"):
        cfg = secret("smtp")
        addrs = [{"email": cfg.get("from_email", cfg.get("user")), "user_name": cfg.get("from_name", BRAND["name"]),
                  "type": "smtp"}]
    return addrs, err


def default_sender(emails):
    for cand in (ENG.get("send_as"), secret("email", "default_from")):
        if cand and cand in emails:
            return cand
    return emails[0]


def deliver(to_email, to_name, subject, html, text, attachments, linked):
    """Send via Zoho (logged on the account). Falls back to the backup SMTP login if set up."""
    senders, _ = sender_options()
    sender = next((x for x in senders if x["email"].lower() == B()['send_from'].lower() and x.get("type") != "smtp"), None)
    if sender is None:  # not listed (or the list couldn't be read): send as the organisation address anyway
        sender = {"email": B()['send_from'], "user_name": f"{B()['name']} Support", "type": "org_email"}
    zoho_err = None
    if linked and sender and sender.get("type") != "smtp":
        try:
            z = zoho_client()
            ids = [z.upload_file(name, data, f"{mt}/{sub}") for name, data, mt, sub in attachments]
            rmod, rid = job_record(ss.job)
            z.send_mail(rid, sender, [{"user_name": to_name or to_email, "email": to_email}],
                        subject, html, ids, module=rmod)
            return f"{to_email} — sent from {sender['email']} via Zoho"
        except ZohoError as e:
            zoho_err = str(e)
    if secret("smtp"):
        send_email(to_email, subject, html, text, attachments)
        return f"{to_email} — sent via backup email" + (f" (Zoho said: {zoho_err})" if zoho_err else "")
    if zoho_err:
        raise RuntimeError(zoho_err)
    raise RuntimeError("Not linked to a Zoho account, and no backup email is set up.")


def send_email(to, subject, body_html, body_text, attachments):
    cfg = secret("smtp")
    if not cfg:
        raise RuntimeError("Email isn't set up in Secrets ([smtp]).")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{cfg.get('from_name', B()['name'])} <{cfg.get('from_email', cfg['user'])}>"
    msg["To"] = to
    if B()["office_email"]:
        msg["Reply-To"] = B()["office_email"]
    msg.set_content(body_text)
    msg.add_alternative(body_html, subtype="html")
    for name, data, maintype, subtype in attachments:
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    host, port = cfg.get("host", "smtp.gmail.com"), int(cfg.get("port", 587))
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
            s.login(cfg["user"], cfg["password"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.starttls(context=ctx)
            s.login(cfg["user"], cfg["password"])
            s.send_message(msg)


def thanks_html():
    review = ""
    if B().get("review_url"):
        review = (f'<a href="{esc(B()["review_url"])}" style="display:inline-block;margin-top:12px;background:#00b5a3;'
                  'color:#ffffff;text-decoration:none;font-weight:bold;padding:10px 18px;border-radius:6px">'
                  '&#9733; Leave us a Google review</a>')
    return f"""
      <div style="background:#1f1450;color:#ffffff;padding:18px 22px;border-left:4px solid #00b5a3;margin-top:4px">
        <div style="font-size:16px;font-weight:bold">Thank you for choosing {esc(B()['name'])}</div>
        <div style="font-size:13px;line-height:1.55;color:#d9d5f5;margin-top:6px">
          We really appreciate your business. For anything you need from here on — questions, changes or
          support — email <a href="mailto:{esc(B()['support_email'])}" style="color:#00b5a3;font-weight:bold">{esc(B()['support_email'])}</a>
          or call <a href="tel:{esc(B()['phone'].replace(' ', ''))}" style="color:#00b5a3;font-weight:bold">{esc(B()['phone'])}</a>
          and our team will pick it up.</div>
        {('<div style="font-size:13px;color:#d9d5f5;margin-top:10px">Happy with the service? A quick Google review really helps us.</div>' + review) if review else ''}
      </div>"""


def customer_email(d):
    first = (d.get("cust_sign_name") or d.get("contact_name") or "").split(" ")[0] or "there"
    done = esc(d.get("work_done") or "").replace("\n", "<br>")
    outstanding = (d.get("outstanding") or "").strip()
    still = (f"<p><b>Still to do:</b> {esc(outstanding)} — we'll be in touch about this.</p>" if outstanding else "")
    html = f"""
    <div style="font-family:Arial,sans-serif;color:#1d2333;max-width:600px">
      <div style="background:#1f1450;color:#fff;padding:18px 22px;border-bottom:3px solid #00b5a3">
        <div style="font-size:12px;letter-spacing:2px;color:#00b5a3;font-weight:bold">{esc(B()['name']).upper()}</div>
        <div style="font-size:20px;font-weight:bold;margin-top:4px">Your engineer visit is complete</div>
      </div>
      <div style="padding:18px 22px;font-size:14px;line-height:1.55">
        <p>Hi {esc(first)},</p>
        <p>Thanks for having us on site today. {esc(d.get('engineer'))} has completed your
        <b>{esc((d.get('visit_type') or 'visit').lower())}</b> at {esc(d.get('customer_name'))}.
        Your job sheet (ref <b>{esc(d.get('job_no'))}</b>) is attached for your records.</p>
        <p style="background:#f4f5fa;border-left:3px solid #00b5a3;padding:10px 12px"><b>Work carried out</b><br>{done}</p>
        {still}
        <p>If anything isn't working as it should, just reply to this email, contact our support team at
        <a href="mailto:{esc(B()['support_email'])}" style="color:#00b5a3">{esc(B()['support_email'])}</a>
        or call us on {esc(B()['phone'])}.</p>
        <p>{esc(B()['signoff'])}</p>
      </div>
      {thanks_html()}
    </div>"""
    text = (f"Hi {first},\n\nThanks for having us on site today. {d.get('engineer')} has completed your "
            f"{(d.get('visit_type') or 'visit').lower()}. Your job sheet ({d.get('job_no')}) is attached.\n\n"
            f"Work carried out:\n{d.get('work_done')}\n\n"
            + (f"Still to do: {outstanding}\n\n" if outstanding else "")
            + f"Any problems, reply to this email, contact {B()['support_email']} or call {B()['phone']}.\n\n{B()['signoff']}"
            + (f"\n\nEnjoyed working with us? Leave us a Google review: {B()['review_url']}" if B().get("review_url") else ""))
    return html, text


def office_email(d):
    flags = []
    if d.get("followup_needed") == "Yes":
        flags.append("FOLLOW-UP VISIT NEEDED")
    if d.get("fault_outcome") and d["fault_outcome"] != "Resolved":
        flags.append(d["fault_outcome"].upper())
    if d.get("cust_unavailable"):
        flags.append("NOT SIGNED BY CUSTOMER")
    if d.get("billable") == "Chargeable":
        flags.append("CHARGEABLE")
    if d.get("subbie_by") is not None:
        flags.append("SUBCONTRACTOR")
    body = note_text(d)
    html = ("<div style='font-family:Arial,sans-serif;font-size:13px'>"
            + (f"<p style='color:#b45309;font-weight:bold'>⚑ {' · '.join(flags)}</p>" if flags else "")
            + f"<pre style='font-family:Arial,sans-serif;white-space:pre-wrap'>{esc(body)}</pre></div>")
    return flags, html, body


def do_sync():
    d = _pdf_fields()
    job = ss.job
    linked = is_linked(job)
    rmod, rid = job_record(job)
    photos = prepare_photos()
    steps = []
    with st.status("Completing job…", expanded=True) as status:
        st.write("Building the PDFs…")
        cust_pdf = build_pdf(d, B(), "customer", photos)
        office_pdf = build_pdf(d, B(), "office", photos)
        ref = d.get("job_no") or new_ref()
        safe_cust = _safe(d.get("customer_name") or "customer")[:40]
        fname = f"{ref}_{safe_cust}.pdf"

        # Zoho
        if DEMO or job.get("module") == "Demo":
            steps.append(("Saved to Zoho", None, "Demo mode — nothing was sent to Zoho"))
        elif not F.get("save_zoho") or not rid:
            steps.append(("Saved to Zoho", None, "Skipped — no Zoho account linked" if not rid else "Skipped"))
        else:
            st.write("Saving to Zoho…")
            z = zoho_client()
            try:
                z.add_note(rid, f"Job sheet {ref} – {d.get('visit_type')} – {d.get('engineer')}", note_text(d), module=rmod)
                z.attach_file(rid, fname, office_pdf, module=rmod)
                for pname, pdata in photos:
                    z.attach_file(rid, f"{ref}_{_safe(pname)}.jpg", pdata, "image/jpeg", module=rmod)
                steps.append(("Saved to Zoho", True, f"Note + PDF{f' + {len(photos)} photo(s)' if photos else ''} added to {d.get('customer_name')}"))
            except ZohoError as e:
                steps.append(("Saved to Zoho", False, str(e)))
            if job.get("module") not in ("Manual",) and F.get("mark_complete"):
                try:
                    if z.mark_completed(job["id"], job.get("module")):
                        steps.append(("Appointment marked complete", True, f"Status set to {z.completed_status}"))
                except ZohoError as e:
                    steps.append(("Appointment marked complete", False, str(e)))

        # Customer email
        if F.get("email_customer") and d.get("contact_email"):
            st.write("Emailing the customer…")
            try:
                h, t = customer_email(d)
                where = deliver(d["contact_email"].strip(), d.get("contact_name"),
                                f"Your {B()['name']} job sheet – {ref}", h, t,
                                [(fname, cust_pdf, "application", "pdf")], linked)
                steps.append(("Customer emailed", True, where))
            except Exception as e:
                steps.append(("Customer emailed", False, str(e)))
        else:
            steps.append(("Customer emailed", None, "Skipped"))

        # Office email
        if F.get("email_office") and B()["office_email"]:
            st.write("Emailing the office…")
            try:
                flags, h, t = office_email(d)
                subj = f"Job sheet {ref} – {d.get('customer_name')} – {d.get('visit_type')}"
                if _brand_tag(d):
                    subj = f"[{d['brand']}] " + subj
                if flags:
                    subj = f"[{flags[0]}] " + subj
                atts = [(fname, office_pdf, "application", "pdf")]
                where = deliver(B()["office_email"], "Office", subj, h, t, atts, linked)
                steps.append(("Office emailed", True, where))
            except Exception as e:
                steps.append(("Office emailed", False, str(e)))
        else:
            steps.append(("Office emailed", None, "Skipped"))

        # Local record
        try:
            (HISTORY / f"{_safe(ref)}-customer.pdf").write_bytes(cust_pdf)
            (HISTORY / f"{_safe(ref)}.json").write_text(json.dumps({
                "ref": ref, "job_id": job["id"], "customer": d.get("customer_name"), "engineer": ENG["name"],
                "visit_type": d.get("visit_type"), "visit_date": F.get("visit_date"),
                "synced_at": datetime.now(UK).isoformat(), "steps": steps}, default=str))
            draft_path(job).unlink(missing_ok=True)
        except OSError:
            pass
        failed = any(s[1] is False for s in steps)
        status.update(label="Finished with some problems" if failed else "Job complete",
                      state="error" if failed else "complete")
    ss.result = {"ref": ref, "steps": steps, "cust_pdf": cust_pdf, "office_pdf": office_pdf,
                 "fname": fname, "customer": d.get("customer_name")}
    ss.screen = "done"


# =====================================================================
#  DONE SCREEN
# =====================================================================
def done_screen():
    r = ss.result
    failed = [s for s in r["steps"] if s[1] is False]
    if r.get("kind") == "build":
        with st.container(key="card-done"):
            section_header("!" if failed else "✓", f"Build {r['ref']} " + ("— needs attention" if failed else "complete"),
                           r["customer"] or "")
            rows = ""
            for label, ok, detail in r["steps"]:
                cls, ico = ("ok", "✓") if ok else (("fail", "!") if ok is False else ("skip", "–"))
                rows += (f'<div class="pe-step-row"><div class="ico {cls}">{ico}</div><div><div class="l">{esc(label)}</div>'
                         f'<div class="d">{esc(detail)}</div></div></div>')
            render_html(rows)
            if failed:
                st.warning("Something didn't save to Zoho. Go back and try again — your build is still there.")
                if st.button("Back to the build to retry", icon=":material/replay:", **FULL):
                    ss.screen = "sheet"
                    st.rerun()
            else:
                st.success("Stage 2: book the install as normal (internal engineer or subbie). When the install job is "
                           "opened, this build fills the sheet in — including the extension list and Wi-Fi details.")
            st.download_button("Build sheet (PDF)", data=r["build_pdf"], file_name=r["fname"], mime="application/pdf",
                               icon=":material/download:", **FULL)
        if st.button("Back to builds", type="primary", icon=":material/arrow_back:", **FULL):
            ss.screen, ss.job, ss.F, ss.result = "jobs", None, {}, None
            ss.home_mode = "Builds"
            _recent_builds.clear()
            st.rerun()
        return
    with st.container(key="card-done"):
        section_header("!" if failed else "✓", f"Job sheet {r['ref']} sent" if not failed else f"Job sheet {r['ref']} — needs attention",
                       r["customer"] or "")
        rows = ""
        for label, ok, detail in r["steps"]:
            cls, ico = ("ok", "✓") if ok else (("fail", "!") if ok is False else ("skip", "–"))
            rows += (f'<div class="pe-step-row"><div class="ico {cls}">{ico}</div><div><div class="l">{esc(label)}</div>'
                     f'<div class="d">{esc(detail)}</div></div></div>')
        render_html(rows)
        if failed:
            st.warning("Something didn't go through. Download the PDF below and send it to the office, "
                       "or go back and try again when you have signal.")
            if st.button("Back to the sheet to retry", icon=":material/replay:", **FULL):
                ss.screen = "sheet"
                st.rerun()
        c1, c2 = st.columns(2)
        c1.download_button("Customer copy", data=r["cust_pdf"], file_name=r["fname"], mime="application/pdf",
                           icon=":material/download:", **FULL)
        c2.download_button("Office copy", data=r["office_pdf"], file_name=r["fname"].replace(".pdf", "_office.pdf"),
                           mime="application/pdf", icon=":material/download:", **FULL)
    if IS_SUBBIE:
        if not failed:
            st.success("Thanks — that's all done. The office has your job sheet, so you can close this page.")
        return
    if st.button("Back to my jobs", type="primary", icon=":material/arrow_back:", **FULL):
        ss.screen = "jobs"
        ss.job = None
        ss.F = {}
        ss.result = None
        st.rerun()


# =====================================================================
#  TOP BAR + ROUTER + HERO
# =====================================================================
with st.container(horizontal=True, vertical_alignment="center", key="topbar"):
    who_line = esc(ENG["name"]) + (" · Subcontractor" if IS_SUBBIE else (" · Office" if IS_ADMIN else ""))
    render_html(f'<div class="pe-brand"><div class="pe-logo">{ICON_TOOL}</div><div><div class="n">{esc(BRAND["name"])} Job Sheets</div>'
                f'<div class="u">{who_line}</div></div></div>')
    if not IS_SUBBIE and st.button("Log out", key="logout", icon=":material/logout:"):
        save_draft()
        for k in list(ss.keys()):
            del ss[k]
        st.rerun()

if IS_SUBBIE and ss.get("_subbie_job") is not None:
    open_job(ss.pop("_subbie_job"))
    st.rerun()

hero_slot = st.empty()
flash = ss.pop("flash", None)
if flash:
    (st.warning if flash[0] == "warn" else st.info)(flash[1])

if ss.screen == "done" and ss.result:
    done_screen()
elif ss.screen == "sheet" and ss.job:
    sheet_screen()
elif IS_SUBBIE:  # no diary for subcontractors — only the job they were sent
    subbie_stop("Job sheet", "Please open the link the office sent you.")
else:
    ss.screen = "jobs"
    jobs_screen()

# hero rendered last so the stepper reflects this run
screen = ss.screen
is_build_view = (screen == "sheet" and building()) or (screen == "done" and (ss.result or {}).get("kind") == "build") \
    or (screen == "jobs" and ss.get("home_mode") == "Builds" and not IS_SUBBIE)
if is_build_view:
    states = {"jobs": ["active", "", ""], "sheet": ["done", "active", ""],
              "done": ["done", "done", "done"]}[screen]
    labels = ["Pick customer", "Build", "Saved to Zoho"]
else:
    sheet_ok = screen == "sheet" and not [p for p in problems() if "signature" not in p.lower() and "sign-off" not in p.lower()]
    signed = screen == "sheet" and bool(F.get("sig_engineer")) and (bool(F.get("sig_customer")) or bool(F.get("cust_unavailable")))
    states = {
        "jobs": ["active", "", "", ""],
        "sheet": ["done", "done" if sheet_ok else "active", "done" if signed else ("active" if sheet_ok else ""), ""],
        "done": ["done", "done", "done", "done"],
    }[screen]
    labels = ["Pick job", "Fill in", "Sign off", "Synced"]
stepper = ""
for i, (lab, stt) in enumerate(zip(labels, states)):
    if i:
        stepper += '<div class="pe-step-sep"></div>'
    stepper += f'<div class="pe-step {stt}"><div class="num">{"✓" if stt == "done" else i + 1}</div><span class="lb">{lab}</span></div>'
hour = datetime.now(UK).hour
greet = "Morning" if hour < 12 else ("Afternoon" if hour < 17 else "Evening")
first = ENG["name"].split(" ")[0]
if screen == "jobs" and is_build_view:
    title, sub = f"{greet}, <span>{esc(first)}</span>", "Stage 1 — build a customer's system remotely, ready for the install."
elif screen == "jobs":
    title, sub = f"{greet}, <span>{esc(first)}</span>", "Your jobs from Zoho. Open one to start the job sheet."
elif screen == "sheet" and building():
    title = f"{esc(F.get('customer_name') or 'New customer')} <span>build</span>"
    sub = "Remote build — no customer sign-off at this stage"
elif screen == "sheet":
    title = f"{esc(F.get('customer_name') or 'New job')} <span>job sheet</span>"
    sub = esc(F.get("visit_type") or "")
    if IS_SUBBIE:
        sub = (f"Hi {esc(first)} — fill this in on site, get the customer to sign, then press "
               f"Complete &amp; sync job. It goes straight to the {esc(B()['name'])} office.")
else:
    bad = ss.result and any(x[1] is False for x in ss.result["steps"])
    title, sub = (("Nearly <span>done</span>", "Some steps need attention — see below.") if bad
                  else ("All <span>done</span>", "The build is saved and ready for the install." if is_build_view
                        else "The job sheet has been sent."))
eyebrow = ('<span class="dot demo"></span>Demo mode — not connected to Zoho' if DEMO
           else '<span class="dot"></span>Connected to Zoho')
render_html(f'<div class="pe-hero"><div><div class="pe-eyebrow">{eyebrow}</div><div class="pe-title">{title}</div>'
            f'<div class="pe-sub">{sub}</div></div><div class="pe-stepper">{stepper}</div></div>', hero_slot)
