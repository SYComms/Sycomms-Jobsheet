"""
Phone Book Manager – lets each customer on a shared Grandstream UCM manage
their own LDAP phone book, and gives SY Comms an admin view to set them up.
"""
from __future__ import annotations

import hashlib
import hmac
import html as html_lib
import inspect
import json
import re
import secrets as pysecrets
import string
import time
from urllib.parse import urlparse

import pandas as pd
import streamlit as st

import importlib

import ucm as _ucm_mod
import phonebook as _pb_mod
import store as _store_mod
import wave as _wave_mod

# Streamlit Cloud re-runs app.py after a GitHub push but can keep OLD copies of these helper files in memory.
# Reloading them every run (cheap) means a push always takes full effect – no reboot needed.
for _m in (_ucm_mod, _pb_mod, _store_mod, _wave_mod):
    importlib.reload(_m)

import phonebook as pb
from store import GitHubStore, LocalStore, StoreError, new_key
import wave as wv
import welcome
from ucm import BASE_DN, PROTECTED_DNS, VERSION, MockUCM, UCMClient, UCMError, dn_for

st.set_page_config(page_title="Phone Book Manager", page_icon="📇", layout="wide")

# ============================================================ design system
CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
:root{--bg:#0A0E1A;--surface:#111827;--surface-2:#161F33;--surface-3:#1C2740;--border:rgba(148,163,184,.14);--border-strong:rgba(148,163,184,.26);--text:#E7EAF3;--muted:#8C98B0;--faint:#5E6A82;--accent:#7C83FF;--accent-2:#38D6F5;--accent-soft:rgba(124,131,255,.14);--good:#34D399;--warn:#FBBF24;--risk:#FB923C;--bad:#F87171;--radius:14px;--grad:linear-gradient(135deg,#7C83FF 0%,#38D6F5 100%);}
html,body,[class*="css"],.stApp,button,input,textarea,select{font-family:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif!important}
.stApp{background:radial-gradient(1200px 500px at 85% -10%,rgba(56,214,245,.07),transparent 60%),radial-gradient(900px 500px at 10% -20%,rgba(124,131,255,.10),transparent 60%),var(--bg)}
[data-testid="stHeader"]{background:transparent}[data-testid="stDecoration"]{display:none}footer{visibility:hidden}
.block-container{padding-top:1.6rem!important;padding-bottom:3rem!important;max-width:1400px}
[data-testid="stSidebar"]{background:linear-gradient(180deg,#0D1322 0%,#0A0E1A 100%);border-right:1px solid var(--border)}
[data-testid="stWidgetLabel"] p{font-size:.76rem!important;font-weight:600!important;color:var(--muted)!important;text-transform:uppercase;letter-spacing:.06em}
[data-testid="stCaptionContainer"]{color:var(--muted)!important}
[class*="st-key-card-"]{background:linear-gradient(180deg,rgba(22,31,51,.85) 0%,rgba(17,24,39,.85) 100%);border:1px solid var(--border)!important;border-radius:var(--radius);padding:22px 22px 18px;box-shadow:0 1px 0 rgba(255,255,255,.03) inset,0 20px 40px -24px rgba(0,0,0,.6);margin-bottom:18px}
[data-baseweb="input"],[data-baseweb="select"]>div,[data-baseweb="textarea"]{background:var(--surface)!important;border:1px solid var(--border-strong)!important;border-radius:10px!important}
[data-baseweb="input"]:focus-within,[data-baseweb="select"]>div:focus-within,[data-baseweb="textarea"]:focus-within{border-color:var(--accent)!important;box-shadow:0 0 0 3px var(--accent-soft)!important}
[data-baseweb="input"]>div,[data-baseweb="base-input"]{background:transparent!important}
.stButton button,.stDownloadButton button,.stFormSubmitButton button{border-radius:10px!important;font-weight:600!important;border:1px solid var(--border-strong)!important;background:var(--surface-2)!important;color:var(--text)!important;transition:all .15s ease}
.stButton button:hover,.stDownloadButton button:hover{border-color:var(--accent)!important;transform:translateY(-1px)}
.stButton button[kind="primary"],.stDownloadButton button[kind="primary"],.stFormSubmitButton button,[data-testid="stBaseButton-primary"]{background:var(--grad)!important;border:none!important;color:#0A0E1A!important;box-shadow:0 8px 24px -10px rgba(124,131,255,.8)}
.stButton button[kind="primary"] p,[data-testid="stBaseButton-primary"] p,.stFormSubmitButton button p,.stDownloadButton button[kind="primary"] p{color:#0A0E1A!important;font-weight:700!important}
[data-testid="stTabs"] [role="tablist"],[data-baseweb="tab-list"]{gap:4px;background:var(--surface);padding:4px;border-radius:12px;border:1px solid var(--border);width:fit-content}
[data-testid="stTabs"] [role="tab"],[data-baseweb="tab"]{border-radius:9px!important;padding:8px 16px!important;color:var(--muted)!important;background:transparent!important}
[data-testid="stTabs"] [role="tab"][aria-selected="true"],[data-baseweb="tab"][aria-selected="true"]{background:var(--surface-3)!important;color:var(--text)!important}
[data-baseweb="tab-highlight"],[data-baseweb="tab-border"],[data-testid="stTabs"] .react-aria-SelectionIndicator{display:none!important}
[data-testid="stDataFrame"]{border:1px solid var(--border);border-radius:12px;overflow:hidden}
[data-testid="stExpander"] details{background:var(--surface);border:1px solid var(--border)!important;border-radius:12px!important}
[data-testid="stAlert"]{border-radius:12px!important}
[data-testid="stFileUploaderDropzone"]{background:var(--surface)!important;border:1.5px dashed var(--border-strong)!important;border-radius:12px!important}
.pe-hero{display:flex;align-items:center;justify-content:space-between;gap:24px;flex-wrap:wrap;padding:6px 2px 22px;margin-bottom:18px;border-bottom:1px solid var(--border)}
.pe-eyebrow{display:inline-flex;align-items:center;gap:8px;font-size:.72rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--accent-2);margin-bottom:8px}
.pe-eyebrow .dot{width:7px;height:7px;border-radius:50%;background:var(--good);box-shadow:0 0 0 4px rgba(52,211,153,.15)}
.pe-eyebrow .dot.off{background:var(--bad);box-shadow:0 0 0 4px rgba(248,113,113,.15)}
.pe-title{font-size:2.05rem;font-weight:800;letter-spacing:-.035em;line-height:1.1;color:var(--text)}
.pe-title span{background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.pe-sub{color:var(--muted);font-size:.95rem;margin-top:8px;max-width:620px}
.pe-stepper{display:flex;align-items:center;gap:6px;background:var(--surface);border:1px solid var(--border);border-radius:999px;padding:6px}
.pe-step{display:flex;align-items:center;gap:8px;padding:7px 14px 7px 7px;border-radius:999px;font-size:.82rem;font-weight:600;color:var(--faint);white-space:nowrap}
.pe-step .num{width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font-size:.72rem;font-weight:700;border:1px solid var(--border-strong)}
.pe-step.done{color:var(--muted)}.pe-step.done .num{background:rgba(52,211,153,.14);border-color:rgba(52,211,153,.45);color:var(--good)}
.pe-step.active{background:var(--surface-3);color:var(--text)}.pe-step.active .num{background:var(--grad);border:none;color:#0A0E1A}
.pe-step-sep{width:14px;height:1px;background:var(--border-strong)}
.pe-section{display:flex;align-items:center;gap:12px;margin-bottom:16px}
.pe-section .badge{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent);font-weight:800;font-size:.85rem;border:1px solid rgba(124,131,255,.3)}
.pe-section .t{font-size:1.08rem;font-weight:700;color:var(--text)}.pe-section .s{font-size:.82rem;color:var(--muted);margin-top:2px}
.pe-chip{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font-size:.76rem;font-weight:600;background:var(--surface-3);color:var(--text);border:1px solid var(--border);white-space:nowrap;margin:0 6px 6px 0}
.pe-chip.accent{background:var(--accent-soft);color:#B9BDFF;border-color:rgba(124,131,255,.3)}
.pe-chip.good{background:rgba(52,211,153,.12);color:var(--good);border-color:rgba(52,211,153,.3)}
.pe-chip.warn{background:rgba(251,191,36,.12);color:var(--warn);border-color:rgba(251,191,36,.3)}
.pe-chip.bad{background:rgba(248,113,113,.12);color:var(--bad);border-color:rgba(248,113,113,.3)}
.pe-logo{width:40px;height:40px;border-radius:12px;background:var(--grad);display:grid;place-items:center;color:#0A0E1A;box-shadow:0 10px 24px -10px rgba(124,131,255,.9)}
.pe-login-head{text-align:center;margin:8vh 0 22px}.pe-login-head .pe-logo{width:54px;height:54px;margin:0 auto 16px;border-radius:16px}
.pe-login-head .t{font-size:1.6rem;font-weight:800;letter-spacing:-.03em;color:var(--text)}.pe-login-head .s{color:var(--muted);font-size:.92rem;margin-top:6px}
.pe-kpi{background:var(--surface);border:1px solid var(--border);border-top:2px solid var(--accent);border-radius:14px;padding:14px 16px}
.pe-kpi .l{font-size:.68rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
.pe-kpi{display:flex;justify-content:space-between;align-items:center}.pe-kpi .v{margin-top:0!important;font-size:1.35rem;font-weight:800;letter-spacing:-.03em;color:var(--text);margin-top:4px}
.pe-brand{display:flex;align-items:center;gap:12px;margin:4px 0 18px}.pe-brand .n{font-weight:800;color:var(--text);font-size:1.02rem}.pe-brand .tg{font-size:.76rem;color:var(--muted)}
.pe-status{display:flex;align-items:center;justify-content:space-between;font-size:.82rem;color:var(--muted);padding:7px 0;border-bottom:1px solid var(--border)}
.pe-status b{color:var(--text);font-weight:600;display:flex;align-items:center;gap:7px}.pe-status .d{width:7px;height:7px;border-radius:50%;background:var(--good)}.pe-status .d.off{background:var(--bad)}
.pe-empty{display:flex;gap:16px;align-items:flex-start;padding:8px 2px}
.pe-empty .ic{width:46px;height:46px;border-radius:12px;background:var(--accent-soft);color:var(--accent);display:grid;place-items:center;flex-shrink:0}
.pe-empty .t{font-weight:700;color:var(--text);margin-bottom:6px}.pe-empty ol{margin:0;padding-left:18px;color:var(--muted);font-size:.88rem;line-height:1.7}
.pe-settings{width:100%;border-collapse:collapse;font-size:.86rem}
.pe-settings td{padding:9px 10px;border-bottom:1px solid var(--border);vertical-align:top}
.pe-settings td:first-child{color:var(--muted);width:38%;font-weight:600}
.pe-settings code{background:var(--surface-3);color:#C9CCFF;padding:2px 7px;border-radius:6px;font-size:.82rem;word-break:break-all}
.pe-note{font-size:.82rem;color:var(--muted);margin-top:10px}
"""
st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)

ICON_BOOK = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><line x1="9" y1="7" x2="16" y2="7"/><line x1="9" y1="11" x2="14" y2="11"/></svg>'
ICON_UPLOAD = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>'
ICON_USERS = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>'


def esc(v):
    return html_lib.escape(str(v if v is not None else ""), quote=True)


def render_html(markup, target=None):
    (target or st).markdown("".join(l.strip() for l in markup.splitlines()), unsafe_allow_html=True)


def chip(text, tone=""):
    return f'<span class="pe-chip {tone}">{esc(text)}</span>'


def section_header(num, title, subtitle=""):
    render_html(f'<div class="pe-section"><div class="badge">{num}</div><div><div class="t">{esc(title)}</div>'
                + (f'<div class="s">{esc(subtitle)}</div>' if subtitle else "") + "</div></div>")


def empty_state(icon, title, steps):
    items = "".join(f"<li>{esc(s)}</li>" for s in steps)
    render_html(f'<div class="pe-empty"><div class="ic">{icon}</div><div><div class="t">{esc(title)}</div><ol>{items}</ol></div></div>')


def _full_width():
    try:
        if "width" in inspect.signature(st.button).parameters:
            return {"width": "stretch"}
    except (TypeError, ValueError):
        pass
    return {"use_container_width": True}


FULL_WIDTH = _full_width()


def columns(spec, **kw):
    try:
        return st.columns(spec, vertical_alignment="bottom", **kw)
    except TypeError:
        return st.columns(spec, **kw)


def show_df(df, **kw):
    try:
        st.dataframe(df, width="stretch", hide_index=True, **kw)
    except TypeError:
        st.dataframe(df, use_container_width=True, hide_index=True, **kw)


def hero(target, eyebrow, title, accent, sub, steps=None, online=True):
    stepper = ""
    if steps:
        parts = []
        for i, (label, state) in enumerate(steps, 1):
            num = "✓" if state == "done" else str(i)
            parts.append(f'<div class="pe-step {state}"><div class="num">{num}</div>{esc(label)}</div>')
        stepper = '<div class="pe-stepper">' + '<div class="pe-step-sep"></div>'.join(parts) + "</div>"
    dot = "dot" if online else "dot off"
    render_html(f'<div class="pe-hero"><div><div class="pe-eyebrow"><span class="{dot}"></span>{esc(eyebrow)}</div>'
                f'<div class="pe-title">{esc(title)} <span>{esc(accent)}</span></div><div class="pe-sub">{esc(sub)}</div></div>'
                f'{stepper}</div>', target)


# ============================================================ config
def cfg(section, key, default=None):
    try:
        return st.secrets[section][key]
    except (KeyError, FileNotFoundError, AttributeError):
        return default
    except Exception:
        return default


BRAND = cfg("app", "brand", "SY Comms")

DEFAULT_BRANDS = {
    "sycomms": {"name": "SY Comms", "email": "support@sycomms.co.uk", "phone": "01743 667419"},
    "syplus": {"name": "SY Plus", "email": "hello@syplus.co.uk", "phone": "0333 360 8280"},
    "swcomms": {"name": "SW Telecoms", "email": "support@southwalestelecoms.co.uk", "phone": "01792 004407"},
}


# ------------------------------------------------------------ data store (phone systems / customers / staff)
def store_settings() -> dict:
    try:
        return dict(st.secrets.get("store", {}))
    except Exception:
        return {}


@st.cache_resource(show_spinner=False)
def _make_store(kind, token, repo, key, path, branch, local_path):
    if kind == "github":
        return GitHubStore(token, repo, key, path=path, branch=branch)
    if kind == "local":
        return LocalStore(local_path, key)
    return None


def get_store():
    s = store_settings()
    if s.get("github_token") and s.get("repo"):
        args = ("github", s["github_token"], s["repo"], s.get("key"), s.get("path", "phonebook-data.json"), s.get("branch", "main"), None)
    elif s.get("local_path"):
        args = ("local", None, None, s.get("key"), None, None, s["local_path"])
    else:
        return None
    stor = _make_store(*args)
    # a store object cached by an older version of the app lacks newer functions – rebuild it
    if stor is not None and not hasattr(stor, "put_file"):
        _make_store.clear()
        stor = _make_store(*args)
    return stor
    return None


@st.cache_data(ttl=30, show_spinner=False)
def _load_store(gen):
    stor = get_store()
    if not stor:
        return {"pbx": {}, "tenants": {}, "staff": {}}, ""
    try:
        return stor.load(), ""
    except Exception as e:
        return {"pbx": {}, "tenants": {}, "staff": {}}, str(e)


def store_data():
    return _load_store(st.session_state.get("store_gen", 0) + _global_gen())


@st.cache_resource
def _gen_box():
    return {"n": 0}


def _global_gen():
    return _gen_box()["n"]


def save(change, message):
    """Apply change(data) to the data store and refresh everyone's view."""
    stor = get_store()
    if not stor:
        raise StoreError("No data store set up yet – see the How to tab")
    who = st.session_state.get("who", "admin")
    stor.update(change, f"{message} (by {who})")
    _gen_box()["n"] += 1
    _load_store.clear()


def _secrets_section(name) -> dict:
    try:
        return {str(k): dict(v) for k, v in st.secrets.get(name, {}).items()}
    except Exception:
        return {}


def tenants() -> dict:
    out = {k: {**v, "_src": "secrets"} for k, v in _secrets_section("tenants").items()}
    out.update({k: {**v, "_src": "store"} for k, v in store_data()[0].get("tenants", {}).items()})
    return out


def staff() -> dict:
    return store_data()[0].get("staff", {})


def brands() -> dict:
    out = {k: dict(v) for k, v in DEFAULT_BRANDS.items()}
    for k, v in (store_data()[0].get("brands") or {}).items():
        out.setdefault(k, {}).update(v)
    return out


def brand_of(slug: str | None = None, key: str | None = None) -> dict:
    """The brand a customer sees (falls back to SY Comms)."""
    bs = brands()
    if slug:
        key = tenants().get(slug, {}).get("brand") or key
    return {"key": key if key in bs else "sycomms", **bs.get(key if key in bs else "sycomms", DEFAULT_BRANDS["sycomms"])}


def support_line(b: dict) -> str:
    return " · ".join(x for x in (b.get("email"), b.get("phone")) if x)


APP_URL = "https://phonebook-manager-wuw8fyefcptrytymdob7ir.streamlit.app/"


def app_url() -> str:
    """Secrets [app] url if it's been set to a real address, otherwise the live app address."""
    u = str(cfg("app", "url", "") or "").strip()
    if not u or "your-app" in u or "<" in u or "example" in u:
        u = APP_URL
    return u.rstrip("/") + "/"


def login_link(brand_key: str) -> str:
    return app_url() if brand_key == "sycomms" else f"{app_url()}?brand={brand_key}"


def pbxs() -> dict:
    """{id: settings} from Secrets ([pbx.<id>] or the old single [ucm]) plus the data store (store wins)."""
    out = {k: {**v, "_src": "secrets"} for k, v in _secrets_section("pbx").items()}
    if not out:
        try:
            if "ucm" in st.secrets:
                legacy = dict(st.secrets["ucm"])
                ldap = dict(st.secrets.get("ldap", {}))
                legacy.setdefault("name", "Main PBX")
                if ldap.get("server"):
                    legacy["ldap_server"] = ldap["server"]
                for a, b in (("port", "ldap_port"), ("tls_mode", "ldap_tls"), ("bind_dn", "bind_dn"), ("bind_password", "bind_password")):
                    if a in ldap:
                        legacy[b] = ldap[a]
                out["main"] = {**legacy, "_src": "secrets"}
        except Exception:
            pass
    out.update({k: {**v, "_src": "store"} for k, v in store_data()[0].get("pbx", {}).items()})
    return out


def pbx_label(pid) -> str:
    p = pbxs().get(pid, {})
    return f"{p.get('name', pid)} ({urlparse(_url(p)).hostname or pid})"


def _url(p: dict) -> str:
    u = str(p.get("url", ""))
    return u if "://" in u or not u else "https://" + u


def tenant_pbx(slug: str) -> str:
    t = tenants().get(slug, {})
    ids = list(pbxs())
    return str(t.get("pbx") or (ids[0] if ids else ""))


def auto_apply(pid) -> bool:
    return bool(pbxs().get(pid, {}).get("auto_apply", True))


def is_mock(pid) -> bool:
    return bool(pbxs().get(pid, {}).get("mock", False))


def get_client(pid):
    p = pbxs().get(pid)
    if not p:
        return None
    url = _url(p)
    endpoint = p.get("endpoint") or (url.rstrip("/") + "/ucm/cgi" if url else None)
    # Cache keyed on the settings, so changing Secrets always builds a fresh connection
    args = (pid, bool(p.get("mock", False)), url, p.get("username", ""), p.get("password", ""),
            endpoint, p.get("mode", "cgi"), bool(p.get("verify_tls", False)), VERSION)
    client = _make_client(*args)
    # Belt and braces: a connection cached by an older version of the app lacks newer functions – rebuild it
    if not all(hasattr(client, f) for f in ("wave_ldap_enabled", "user_contact_settings", "list_departments")):
        _make_client.clear()
        client = _make_client(*args)
    return client


@st.cache_resource(show_spinner=False)
def _make_client(pid, mock, url, username, password, endpoint, mode, verify_tls, version):
    if mock:
        m = MockUCM()
        # demo data so the app has something to show
        for slug, t in tenants().items():
            if tenant_pbx(slug) != pid:
                continue
            dn = dn_for(t.get("phonebook", slug))
            m.ensure_phonebook(t.get("phonebook", slug))
            if not m.books[dn]:
                for c in [
                    {"accountnumber": "01743123456", "calleridname": "Acme Plumbing", "department": "Acme Plumbing Ltd", "mobilenumber": "07700900123"},
                    {"accountnumber": "01952654321", "calleridname": "Jane Smith", "department": "Smith & Co Accountants", "homenumber": "01952654300", "email": "jane@smithco.co.uk", "position": "Partner"},
                    {"accountnumber": "01691777888", "calleridname": "Oswestry Motors", "department": "Oswestry Motors", "mobilenumber": ""},
                ]:
                    m.add_contact(dn, {**{f: "" for f in pb.FIELDS}, **c})
        return m
    if not url:
        return None
    return UCMClient(base_url=url, username=username, password=password,
                     endpoint=endpoint, mode=mode, verify_tls=verify_tls)


# ============================================================ passwords
def hash_password(pw: str) -> str:
    salt = pysecrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"pbkdf2${200_000}${salt}${h}"


def check_password(pw: str, stored: str) -> bool:
    try:
        algo, iters, salt, h = stored.split("$")
        if algo != "pbkdf2":
            return False
        test = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(iters)).hex()
        return hmac.compare_digest(test, h)
    except Exception:
        return False


def generate_password(n=14) -> str:
    alphabet = "".join(c for c in string.ascii_letters + string.digits if c not in "O0Il1")
    return "".join(pysecrets.choice(alphabet) for _ in range(n))


def slugify(name: str) -> str:
    s = re.sub(r"\b(ltd|limited|llp|plc|uk|the)\b\.?", "", name.lower())
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s[:24] or "customer"


# ============================================================ login
def login_screen():
    try:
        qb = st.query_params.get("brand")
    except Exception:
        qb = None
    b = brand_of(key=qb)
    _, mid, _ = st.columns([1, 1.1, 1])
    with mid:
        render_html(f'<div class="pe-login-head"><div class="pe-logo">{ICON_BOOK}</div>'
                    f'<div class="t">Phone Book Manager</div><div class="s">Manage the contacts your {esc(b["name"])} desk phones can search</div></div>')
        with st.container(key="card-login"):
            locked_until = st.session_state.get("locked_until", 0)
            if time.time() < locked_until:
                st.error(f"Too many attempts – try again in {int(locked_until - time.time())} seconds.")
                return
            with st.form("login"):
                user = st.text_input("Username").strip().lower()
                pw = st.text_input("Password", type="password")
                ok = st.form_submit_button("Sign in", **FULL_WIDTH)
            if ok:
                admin_pw = cfg("app", "admin_password")
                t = tenants().get(user)
                sm = staff().get(user)
                if user == "admin" and admin_pw and hmac.compare_digest(pw, str(admin_pw)):
                    st.session_state.update(role="admin", tenant=None, who="admin", owner=True)
                    st.rerun()
                elif sm and not sm.get("disabled") and check_password(pw, sm.get("password_hash", "")):
                    st.session_state.update(role="admin", tenant=None, who=user, owner=False)
                    st.rerun()
                elif t and t.get("password_hash") and check_password(pw, t["password_hash"]) and not t.get("disabled"):
                    st.session_state.update(role="tenant", tenant=user, who=user)
                    st.rerun()
                else:
                    n = st.session_state.get("fails", 0) + 1
                    st.session_state["fails"] = n
                    if n >= 5:
                        st.session_state["locked_until"] = time.time() + 120
                        st.session_state["fails"] = 0
                    st.error("Username or password not recognised.")
        st.caption(f"Need help? Contact {b['name']}: {support_line(b)}")


# ============================================================ PBX helpers
def load_contacts(client, dn, force=False):
    key = f"contacts::{id(client)}::{dn}"
    if force or key not in st.session_state:
        st.session_state[key] = client.list_contacts(dn)
    return st.session_state[key]


def publish(client, dn, changes, apply=True, wave_dept=None) -> dict:
    ops = ([("remove", c) for c in changes["remove"]] + [("update", c) for c in changes["update"]]
           + [("add", c) for c in changes["add"]])
    errors, done = [], 0
    bar = st.progress(0.0, text="Publishing to the phone system…")
    for i, (kind, c) in enumerate(ops, 1):
        try:
            if kind in ("remove", "update"):
                client.delete_contact(dn, c["accountnumber"])
            if kind in ("add", "update"):
                client.add_contact(dn, c)
            done += 1
        except (UCMError, Exception) as e:  # keep going, report at the end
            errors.append({"Contact": c.get("calleridname"), "Number": c.get("accountnumber"), "Action": kind, "Error": str(e)[:160]})
        bar.progress(i / max(len(ops), 1), text=f"Publishing… {i}/{len(ops)}")
    client.refresh_phonebook(dn)
    wave_res = None
    if wave_dept:
        bar.progress(1.0, text="Updating Wave contacts…")
        try:
            wave_res = wv.sync(client, int(wave_dept), client.list_contacts(dn))
            for e in wave_res["errors"]:
                errors.append({"Contact": "Wave", "Number": "-", "Action": "wave", "Error": str(e)[:160]})
        except Exception as e:
            errors.append({"Contact": "Wave", "Number": "-", "Action": "wave", "Error": str(e)[:160]})
    applied = False
    if apply and (done or (wave_res and (wave_res["added"] or wave_res["updated"] or wave_res["removed"]))):
        try:
            client.apply_changes()
            applied = True
        except Exception as e:
            errors.append({"Contact": "-", "Number": "-", "Action": "apply", "Error": str(e)[:160]})
    bar.empty()
    return {"done": done, "errors": errors, "applied": applied, "at": time.strftime("%H:%M"), "wave": wave_res}


def load_wave_contacts(client, dept_id, force=False):
    """Wave-only customers: their contact list IS their department's External Contacts."""
    key = f"contacts::{id(client)}::wave{dept_id}"
    if force or key not in st.session_state:
        seen, out = set(), []
        for w in client.list_external(int(dept_id)):
            c = wv.from_wave(w)
            if c["accountnumber"] and c["accountnumber"] not in seen:
                seen.add(c["accountnumber"])
                out.append(c)
        st.session_state[key] = sorted(out, key=lambda c: (c["calleridname"] or c["accountnumber"]).lower())
    return st.session_state[key]


def publish_wave_only(client, dept_id, current, changes, apply=True) -> dict:
    want = {c["accountnumber"]: c for c in current}
    for c in changes["remove"]:
        want.pop(c["accountnumber"], None)
    for c in changes["update"] + changes["add"]:
        want[c["accountnumber"]] = c
    with st.spinner("Updating your Wave contacts…"):
        r = wv.sync(client, int(dept_id), list(want.values()))
    errors = [{"Contact": "Wave", "Number": "-", "Action": "wave", "Error": str(e)[:160]} for e in r["errors"]]
    changed = r["added"] + r["updated"] + r["removed"]
    applied = False
    if apply and changed:
        try:
            client.apply_changes()
            applied = True
        except Exception as e:
            errors.append({"Contact": "-", "Number": "-", "Action": "apply", "Error": str(e)[:160]})
    return {"done": changed, "errors": errors, "applied": applied, "at": time.strftime("%H:%M"), "wave": r}


# ============================================================ tenant view
def tenant_view(slug: str, as_admin=False):
    t = tenants().get(slug, {})
    prefix = t.get("phonebook", slug)
    dn = dn_for(prefix)
    name = t.get("name", slug)
    wave_only = bool(t.get("wave_only"))
    wdept = t.get("wave_dept_id")
    pid = tenant_pbx(slug)
    client = get_client(pid)
    hero_slot = st.empty()

    if as_admin:
        if st.button("← Back to admin"):
            st.session_state.pop("admin_as", None)
            st.rerun()

    pending = st.session_state.get(f"pending::{slug}")
    result = st.session_state.get(f"result::{slug}")

    online = True
    contacts = []
    try:
        if client is None:
            raise UCMError("this customer's phone system isn't set up in Secrets")
        if wave_only:
            if not wdept:
                raise UCMError("this customer isn't linked to a Wave department yet")
            contacts = load_wave_contacts(client, wdept)
        else:
            contacts = load_contacts(client, dn)
    except Exception as e:
        online = False
        st.error(f"Couldn't reach the phone system just now. Please try again shortly. ({str(e)[:120]})")

    # ---------------------------------------------------- 01 current phone book
    with st.container(key="card-current"):
        c1, c2, c3 = st.columns([3, 1, 1])
        with c1:
            section_header("01", "Your phone book", f"{len(contacts)} contacts in your company directory (Wave app and desk phones)" if wave_only
                           else f"{len(contacts)} contacts your phones can search right now")
        with c2:
            if st.button("↻ Refresh", key="refresh", **FULL_WIDTH):
                st.session_state.pop(f"contacts::{id(client)}::wave{wdept}" if wave_only else f"contacts::{id(client)}::{dn}", None)
                st.rerun()
        with c3:
            st.download_button("Download CSV", pb.export_csv(contacts), file_name=f"{prefix}-phonebook.csv",
                               mime="text/csv", disabled=not contacts, **FULL_WIDTH)
        if contacts:
            q = st.text_input("Search", placeholder="Name, company or number", label_visibility="collapsed")
            df = pb.to_display(contacts)
            if q:
                ql = q.lower()
                df = df[df.apply(lambda r: ql in " ".join(map(str, r.values)).lower(), axis=1)]
            show_df(df, height=min(420, 38 + 35 * max(len(df), 1)))
        elif online:
            empty_state(ICON_BOOK, "Your phone book is empty", [
                "Download the template below and fill in your contacts",
                "Upload it in step 02",
                "Check the changes and press Publish – your phones update straight away",
            ])

    # ---------------------------------------------------- 02 make changes
    with st.container(key="card-changes"):
        section_header("02", "Make changes", "Upload a spreadsheet, or edit your contacts online")
        tab_up, tab_edit = st.tabs(["Upload a file", "Edit online"])
        with tab_up:
            a, b = st.columns([2, 1])
            with a:
                up = st.file_uploader("CSV or Excel file", type=["csv", "xlsx", "xls"], key=f"up::{slug}::{st.session_state.get('up_gen', 0)}")
            with b:
                st.download_button("Download template", pb.template_csv(), file_name="phonebook-template.csv", mime="text/csv", **FULL_WIDTH)
                mode = st.radio("When I upload", ["Replace my whole phone book", "Only add or update contacts"],
                                key="upmode", help="Replace removes anyone who isn't in your file.")
            if up is not None:
                try:
                    raw = pb.read_upload(up)
                    auto, guessed = pb.suggest_mapping(raw)
                    fkey = f"{slug}::{up.name}::{up.size}"
                    targets = ["", "calleridname", "department", "accountnumber", "mobilenumber", "homenumber",
                               "email", "position", "firstname", "lastname", "fax"]
                    by_col = {v: k for k, v in auto.items()}
                    render_html('<div class="pe-section" style="margin-top:6px"><div class="badge">✓</div><div>'
                                '<div class="t">Match your columns</div><div class="s">Check each column of your file goes to the '
                                'right place – change any that are wrong</div></div></div>')
                    for col, why in guessed.items():
                        st.info(f"We think “{col}” is **{pb.DISPLAY[by_col[col]]}** ({why}) – change it below if not.")
                    mapping = {}
                    cols = list(raw.columns)
                    for i in range(0, len(cols), 3):
                        row = st.columns(3)
                        for j, col in enumerate(cols[i:i + 3]):
                            with row[j]:
                                sample = ", ".join(str(v) for v in raw[col].head(3).tolist() if str(v).strip())[:60]
                                pick = st.selectbox(f"“{col}”", targets, index=targets.index(by_col.get(col, "")),
                                                    format_func=lambda k: "— don't import —" if not k else pb.DISPLAY[k],
                                                    key=f"map::{fkey}::{col}", help=f"e.g. {sample}" if sample else "Empty column")
                                if pick:
                                    if pick in mapping:
                                        st.caption(f"⚠ {pb.DISPLAY[pick]} is already set from “{mapping[pick]}” – only one column can be used.")
                                    else:
                                        mapping[pick] = col
                    checks = pb.sanity_check(raw, mapping)
                    for level, msg in checks:
                        {"error": st.error, "warning": st.warning, "info": st.caption}[level](msg)
                    if mapping:
                        prev, _ = pb.normalise(raw.head(6), mapping)
                        if prev:
                            st.caption("How your first few contacts will look:")
                            show_df(pb.to_display(prev, [f for f in ["calleridname", "department", "accountnumber", "mobilenumber",
                                                                      "homenumber", "email", "position"] if f in mapping
                                                         or (f == "calleridname")]))
                    has_err = any(l == "error" for l, _ in checks)
                    warns = [m for l, m in checks if l == "warning"]
                    ok = True
                    if warns and not has_err:
                        ok = st.checkbox("I've checked the warnings above – carry on", key=f"mapok::{fkey}")
                    if st.button("Check my file", type="primary", key="check_file", disabled=has_err or not ok):
                        good, problems = pb.normalise(raw, mapping)
                        st.session_state[f"pending::{slug}"] = {
                            "contacts": good, "problems": problems, "replace": mode.startswith("Replace"),
                            "source": f"file “{up.name}”"}
                        st.session_state.pop(f"result::{slug}", None)
                        st.rerun()
                except Exception as e:
                    st.error(f"Couldn't read that file: {e}")
        with tab_edit:
            st.caption("Change, add (bottom row) or delete rows, then press Review my edits. Nothing changes on your phones until you publish.")
            edit_cols = ["calleridname", "department", "accountnumber", "mobilenumber", "homenumber", "email", "position"]
            edited = st.data_editor(pb.to_display(contacts, edit_cols), num_rows="dynamic", hide_index=True,
                                    key=f"editor::{slug}::{st.session_state.get('ed_gen', 0)}", **FULL_WIDTH)
            if st.button("Review my edits", type="primary", key="review_edits"):
                rev = {v: k for k, v in pb.DISPLAY.items()}
                good, problems = pb.normalise(edited.fillna(""), {rev[c]: c for c in edited.columns})
                st.session_state[f"pending::{slug}"] = {"contacts": good, "problems": problems, "replace": True, "source": "online edits"}
                st.session_state.pop(f"result::{slug}", None)
                st.rerun()

    # ---------------------------------------------------- 03 review & publish
    changes = None
    with st.container(key="card-review"):
        section_header("03", "Review & publish", "Nothing changes on your phones until you press Publish")
        if result:
            if result["errors"]:
                st.warning(f"Published {result['done']} change(s) at {result['at']}, but {len(result['errors'])} didn't go through:")
                show_df(pd.DataFrame(result["errors"]))
            else:
                st.success(f"Done – {result['done']} change(s) published at {result['at']}. "
                           + ("" if wave_only else "Your phones will see them on their next search.")
                           + ("Your company directory (Wave app and desk phones) is up to date." if wave_only else (" Your Wave app contacts have been updated too." if result.get("wave") else "")))
            if result["done"] and not result["applied"]:
                st.info("Changes are saved on the phone system and will go live after the next system update.")
        if not pending:
            if not result:
                empty_state(ICON_UPLOAD, "No changes waiting", [
                    "Upload a file or edit your contacts online in step 02",
                    "We'll show you exactly what will be added, changed and removed",
                    "Press Publish to send it to your phones",
                ])
        else:
            changes = pb.diff(contacts, pending["contacts"], pending["replace"])
            n_changes = len(changes["add"]) + len(changes["update"]) + len(changes["remove"])
            render_html(
                f'<div style="margin-bottom:10px">From {esc(pending["source"])}: '
                + chip(f"{len(changes['add'])} new", "good") + chip(f"{len(changes['update'])} changed", "accent")
                + chip(f"{len(changes['remove'])} removed", "bad" if changes["remove"] else "")
                + chip(f"{len(changes['same'])} unchanged")
                + (chip(f"{len(pending['problems'])} skipped", "warn") if pending["problems"] else "") + "</div>")
            tabs = st.tabs(["New", "Changed", "Removed", "Skipped rows"])
            for tab, key in zip(tabs[:3], ["add", "update", "remove"]):
                with tab:
                    if changes[key]:
                        show_df(pb.to_display(changes[key]), height=min(320, 38 + 35 * len(changes[key])))
                    else:
                        st.caption("Nothing here.")
            with tabs[3]:
                if pending["problems"]:
                    st.caption("These rows won't be published. Fix them in your file and upload again if you need them.")
                    show_df(pd.DataFrame(pending["problems"]))
                else:
                    st.caption("Every row was fine.")

            risky = pending["replace"] and len(contacts) >= 5 and len(changes["remove"]) > len(contacts) * 0.5
            confirmed = True
            if risky:
                st.warning(f"This will remove {len(changes['remove'])} of your {len(contacts)} existing contacts.")
                confirmed = st.checkbox("Yes, I want to remove them", key="confirm_remove")
            b1, b2, _ = st.columns([1.2, 1, 3])
            with b1:
                go = st.button(f"Publish {n_changes} change{'s' if n_changes != 1 else ''}", type="primary",
                               disabled=(n_changes == 0 or not confirmed or not online), **FULL_WIDTH)
            with b2:
                if st.button("Discard", **FULL_WIDTH):
                    st.session_state.pop(f"pending::{slug}", None)
                    st.session_state["up_gen"] = st.session_state.get("up_gen", 0) + 1
                    st.rerun()
            if go:
                res = (publish_wave_only(client, wdept, contacts, changes, auto_apply(pid)) if wave_only
                       else publish(client, dn, changes, auto_apply(pid), t.get("wave_dept_id")))
                if t.get("xml_on"):
                    try:
                        write_phone_file(slug)
                    except Exception as e:
                        res["errors"].append({"Contact": "Desk phones", "Number": "-", "Action": "file", "Error": str(e)[:160]})
                st.session_state[f"result::{slug}"] = res
                st.session_state.pop(f"pending::{slug}", None)
                st.session_state.pop(f"contacts::{id(client)}::wave{wdept}" if wave_only else f"contacts::{id(client)}::{dn}", None)
                st.session_state["up_gen"] = st.session_state.get("up_gen", 0) + 1
                st.session_state["ed_gen"] = st.session_state.get("ed_gen", 0) + 1
                st.rerun()

    # ---------------------------------------------------- 04 phone setup
    with st.container(key="card-setup"):
        section_header("04", "Your desk phones", "How your desk phones get this contact list")
        if t.get("xml_on") and not as_admin:
            st.success("Your Wave app and desk phones use this one contact list. Desk phones pick up changes on their "
                       "next download (about every 2 hours).")
            if t.get("xml_show"):
                with st.expander("Desk-phone download settings"):
                    customer_download_settings(slug)
        if as_admin:
            with st.expander("Desk-phone settings (admin)", expanded=False):
                phone_download_panel(slug, key=f"tv::{slug}")
        elif not t.get("xml_on"):
            st.caption("Your contacts appear in the Wave app automatically. Your desk phones are set up by "
                       f"{brand_of(slug)['name']} support – {support_line(brand_of(slug))}.")

    # hero last so the stepper reflects this run
    steps = [("Prepare", "done" if pending or result else "active"),
             ("Review", "done" if result and not pending else ("active" if pending else "")),
             ("Publish", "done" if result and not pending else "")]
    hero(hero_slot, f"{brand_of(slug)['name']} · {name} · {'admin view' if as_admin else 'connected'}" if online
         else f"{brand_of(slug)['name']} · {name} · offline",
         "Your shared", "phone book", "Keep the contacts on your desk phones up to date – no support ticket needed.",
         steps, online)

    if not as_admin:
        with st.sidebar:
            sidebar_brand(brand_of(slug)["name"])
            render_html(f'<div class="pe-status">Company<b>{esc(name)}</b></div>'
                        f'<div class="pe-status">Phone system<b><span class="d{"" if online else " off"}"></span>{"Online" if online else "Offline"}</b></div>'
                        f'<div class="pe-status">Contacts<b>{len(contacts)}</b></div>')
            st.write("")
            st.caption(f"Questions? {brand_of(slug)['name']}: {support_line(brand_of(slug))}")
            if st.button("Log out", **FULL_WIDTH):
                st.session_state.clear()
                st.rerun()


def sidebar_brand(label=None):
    render_html(f'<div class="pe-brand"><div class="pe-logo">{ICON_BOOK}</div><div><div class="n">Phone Book Manager</div>'
                f'<div class="tg">{esc(label or BRAND)}</div></div></div>')


# ============================================================ admin view
def ldap_esc(v: str) -> str:
    """Escape a value for use inside an LDAP filter."""
    return "".join({"\\": r"\5c", "(": r"\28", ")": r"\29", "*": r"\2a"}.get(ch, ch) for ch in str(v))


def ldap_settings(prefix: str, pid: str, dept: str | None = None) -> dict:
    p = pbxs().get(pid, {})
    host = p.get("ldap_server") or urlparse(_url(p)).hostname or "your-pbx"
    if dept:
        # Department method (Richard's standard): one shared LDAP tree, each phone filters on its customer's department
        d = ldap_esc(dept)
        return {
            "host": host, "port": str(p.get("ldap_port", 389)), "tls": p.get("ldap_tls") or "StartTLS",
            "base": f"ou=pbx,{BASE_DN}",
            "user": p.get("bind_dn", f"cn=admin,{BASE_DN}"),
            "password": p.get("bind_password", ""),
            "name_filter": f"(&(Department={d})(CallerIDName=%))",
            "number_filter": f"(&(Department={d})(AccountNumber=%))",
            "name_attr": "CallerIDName",
            "number_attr": "AccountNumber",
            "display": "%CallerIDName",
            "dept": dept,
        }
    return {
        "host": host, "port": str(p.get("ldap_port", 389)), "tls": p.get("ldap_tls_book") or "LDAP",
        "base": dn_for(prefix),
        "user": p.get("bind_dn", f"cn=admin,{BASE_DN}"),
        "password": p.get("bind_password", ""),
        "name_filter": "(|(CallerIDName=%)(FirstName=%)(LastName=%)(Department=%))",
        "number_filter": "(|(AccountNumber=%)(MobileNumber=%)(HomeNumber=%))",
        "name_attr": "CallerIDName Department",
        "number_attr": "AccountNumber MobileNumber HomeNumber",
        "display": "%CallerIDName",
    }


TLS_YEALINK = {"LDAP": 0, "STARTTLS": 1, "LDAPS": 2}   # Yealink ldap.tls_mode: 0 LDAP, 1 LDAP TLS Start, 2 LDAPS


def settings_table(rows):
    body = "".join(f"<tr><td>{esc(k)}</td><td><code>{esc(v)}</code></td></tr>" for k, v in rows)
    render_html(f'<table class="pe-settings">{body}</table>')


def toml_str(v: str) -> str:
    v = str(v)
    return f"'{v}'" if '"' in v or "\\" in v else f'"{v}"'


@st.cache_data(ttl=60, show_spinner=False)
def _pbx_status(pid, key):
    """(online, {dn: count}, error) – cached for a minute so the admin pages stay quick."""
    client = get_client(pid)
    if client is None:
        return False, {}, "not set up"
    try:
        return True, client.phonebook_counts(), ""
    except Exception as e:
        if "Paused" in str(e) or getattr(e, "status", None) in (-37, -121, -45, -68):
            return False, {}, str(e)[:250]
        try:  # one fresh retry – covers an expired PBX session or a network blip
            if hasattr(client, "auth"):
                client.cookie = None
            return True, client.phonebook_counts(), ""
        except Exception as e2:
            return False, {}, str(e2)[:250]


@st.cache_data(ttl=300, show_spinner=False)
def _root_extensions(pid, key):
    """Extensions sitting in the top-level department of a SHARED PBX – their Wave users can see every customer."""
    client = get_client(pid)
    if client is None or not hasattr(client, "list_departments"):
        return []
    try:
        depts = client.list_departments()
        if len([d for d in depts if d["id"] != 1]) < 2:   # not shared – nothing to flag
            return []
        return [u for u in client.list_extension_users() if u["department_id"] == 1]
    except Exception:
        return []


def root_extensions(pid):
    p = pbxs().get(pid, {})
    return _root_extensions(pid, (p.get("url"), p.get("username"), p.get("password"), p.get("endpoint"), p.get("mock"),
                                  VERSION, st.session_state.get("status_gen", 0) + _global_gen()))


def pbx_status(pid):
    p = pbxs().get(pid, {})
    return _pbx_status(pid, (p.get("url"), p.get("username"), p.get("password"), p.get("endpoint"), p.get("mock"),
                             VERSION, st.session_state.get("status_gen", 0) + _global_gen()))


@st.cache_data(ttl=60, show_spinner=False)
def _dept_list(pid, key):
    return get_client(pid).list_departments()


def dept_list(pid):
    try:
        return _dept_list(pid, (VERSION, st.session_state.get("dept_gen", 0)))
    except Exception:
        return []


def _apply_if(pid, client):
    if auto_apply(pid):
        try:
            client.apply_changes()
        except Exception:
            pass


def _extension_mover(slug, client, pid, d, users, dmap):
    members = [u for u in users if u["department_id"] == d["id"]]
    with st.expander(f"Extensions in {d['name']} ({len(members)})"):
        if members:
            st.caption(", ".join(f"{u['extension']} {u['name']}".strip() for u in sorted(members, key=lambda x: x["extension"])))
        rng = st.text_input("Move extensions into this department", placeholder="e.g. 2000-2010, 2015", key=f"wext::{slug}")
        want = wv.parse_extensions(rng)
        found = [u for u in users if u["extension"] in want]
        if want:
            others = [u for u in found if u["department_id"] not in (1, d["id"])]
            st.caption(f"{len(found)} of {len(want)} extension(s) found on this PBX."
                       + (f" {len(others)} are currently in another customer's department: "
                          + ", ".join(f"{u['extension']} ({dmap.get(u['department_id'], {}).get('name', '?')})" for u in others) if others else ""))
        if st.button("Move them", key=f"wmove::{slug}", disabled=not found):
            client.move_users_to_department([u["user_id"] for u in found], d["id"])
            _apply_if(pid, client)
            st.success(f"Moved {len(found)} extension(s) into {d['name']}.")


def wave_panel(slug: str, t: dict):
    """Link a customer's phone book to their PBX department so Wave shows only their contacts."""
    pid = tenant_pbx(slug)
    client = get_client(pid)
    dn = dn_for(t.get("phonebook", slug))
    render_html('<div class="pe-section" style="margin-top:14px"><div class="badge">W</div><div><div class="t">Wave contacts</div>'
                '<div class="s">Mirror this phone book into the customer\'s department so their Wave app shows only their contacts</div></div></div>')
    if client is None:
        st.caption("This customer's phone system isn't set up.")
        return
    try:
        depts = client.list_departments()
    except Exception as e:
        st.error(f"Couldn't read departments from the PBX: {e}")
        return
    dmap = {d["id"]: d for d in depts}
    linked = t.get("wave_dept_id")
    if st.session_state.get("wave_done"):
        msg, errs = st.session_state.pop("wave_done")
        st.success(msg)
        for e in errs[:10]:
            st.caption(f"⚠ {e}")

    if t.get("wave_only") and linked and int(linked) in dmap:
        d = dmap[int(linked)]
        try:
            users = client.list_extension_users()
            n_wave = len(client.list_external(d["id"]))
        except Exception as e:
            users, n_wave = [], "?"
            st.error(str(e))
        members = [u for u in users if u["department_id"] == d["id"]]
        par = dmap.get(d["father_id"]) if d["father_id"] not in (0, 1) else None
        st.info(f"**Department method** – {(par['name'] + ' → ') if par else ''}**{d['name']}** · {len(members)} extension(s) · "
                f"{n_wave} contact(s). One contact list for their Wave app and (once set up) their desk phones.")
        if d["policy_id"] != 3 or (par and par["policy_id"] != 3):
            st.warning("Set Contact Privileges to 'Department & Sub-Department Contacts' on the PBX (Contacts → Department "
                       "Management) – at the moment this customer can see other customers' contacts.")
        _extension_mover(slug, client, pid, d, users, dmap)
        return

    if linked and int(linked) in dmap:
        d = dmap[int(linked)]
        try:
            users = client.list_extension_users()
            n_wave = len(client.list_external(d["id"]))
        except Exception as e:
            users, n_wave = [], "?"
            st.error(str(e))
        members = [u for u in users if u["department_id"] == d["id"]]
        st.success(f"Linked to department **{d['name']}** · {len(members)} extension(s) · {n_wave} Wave contact(s). "
                   "Every publish now updates their Wave contacts too.")
        if d["policy_id"] != 3:
            st.warning("This department's Contact Privileges aren't 'Department & Sub-Department Contacts', so its users may see "
                       "other customers. Change it on the PBX: Contacts → Department Management → edit.")
        c1, c2 = st.columns(2)
        with c1:
            if st.button("Sync to Wave now", key=f"wsync::{slug}", **FULL_WIDTH):
                with st.spinner("Updating Wave contacts…"):
                    r = wv.sync(client, d["id"], client.list_contacts(dn))
                    _apply_if(pid, client)
                st.success(f"Wave: {r['added']} added, {r['updated']} updated, {r['removed']} removed, {r['same']} already right.")
                for e in r["errors"][:10]:
                    st.caption(f"⚠ {e}")
        with c2:
            if st.button("Unlink (keeps Wave contacts)", key=f"wunlink::{slug}", **FULL_WIDTH):
                save(lambda dd: [dd["tenants"][slug].pop(k, None) for k in ("wave_dept_id", "wave_dept_name")], f"Unlink Wave for {slug}")
                st.rerun()
        with st.expander("Switch to the department method (recommended)"):
            st.caption(f"Copies their phone book into **{d['name']}** one last time, then the department becomes their only contact "
                       f"list (Wave and desk phones). Their old phone book ({dn}) is left on the PBX untouched – re-point their "
                       "desk phones using Phone settings, then you can delete it on the PBX.")
            if st.button("Switch now", key=f"wswitch::{slug}"):
                with st.spinner("Copying…"):
                    r = wv.sync(client, d["id"], client.list_contacts(dn))
                    _apply_if(pid, client)
                save(lambda dd: dd["tenants"][slug].update(wave_only=True), f"Switch {slug} to the department method")
                st.session_state["wave_done"] = (f"{t.get('name', slug)} now uses the department method – {r['added']} added, "
                                                 f"{r['updated']} updated, {r['same']} already there.", r["errors"])
                st.rerun()
        _extension_mover(slug, client, pid, d, users, dmap)
        return

    if linked:
        st.warning("The department this customer was linked to no longer exists on the PBX – link it again below.")
    choices = [d for d in depts if d["id"] != 1]
    new_name = wv.dept_name_for(t.get("name", slug))
    norm = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())
    guess = next((d["id"] for d in choices if norm(d["name"]) in (norm(t.get("name", "")), norm(slug), norm(new_name))), "new")
    opts = ["new"] + [d["id"] for d in choices]
    pick = st.selectbox("Their department on the PBX", opts, index=opts.index(guess),
                        format_func=lambda k: f"➕ Create a new department: {new_name}" if k == "new"
                        else f"{dmap[k]['name']} ({dmap[k]['users']} member{'s' if dmap[k]['users'] != 1 else ''})",
                        key=f"wpick::{slug}")
    if st.button("Preview", key=f"wprev::{slug}"):
        try:
            book = client.list_contacts(dn)
            existing = [] if pick == "new" else client.list_external(int(pick))
            st.session_state[f"wpv::{slug}"] = {"pick": pick, "pv": wv.merge_preview(book, existing), "book": len(book)}
        except Exception as e:
            st.error(str(e))
    pvs = st.session_state.get(f"wpv::{slug}")
    if pvs and pvs["pick"] == pick:
        pv = pvs["pv"]
        st.info(
            (f"New department **{new_name}** will be created (only its own members can see it). " if pick == "new" else
             f"**{dmap[int(pick)]['name']}** has {pv['wave_before']} Wave contact(s) now. ")
            + (f"{len(pv['to_book'])} of them aren't in the phone book yet and will be **added to it** – nothing is deleted. " if pv["to_book"] else "")
            + (f"{len(pv['dupes'])} duplicate number(s) will be tidied up. " if pv["dupes"] else "")
            + f"Afterwards the phone book has **{pv['book_after']}** contacts and Wave will match it exactly.")
        if st.button("Link & sync now", type="primary", key=f"wgo::{slug}"):
            with st.spinner("Linking…"):
                try:
                    dept_id = client.add_department(new_name) if pick == "new" else int(pick)
                    errs = []
                    for c in pv["to_book"]:
                        try:
                            client.add_contact(dn, c)
                        except Exception as e:
                            errs.append(f"{c['calleridname']} ({c['accountnumber']}): {e}")
                    client.refresh_phonebook(dn)
                    r = wv.sync(client, dept_id, client.list_contacts(dn))
                    _apply_if(pid, client)
                    dname = new_name if pick == "new" else dmap[int(pick)]["name"]
                    save(lambda dd: dd["tenants"][slug].update(wave_dept_id=dept_id, wave_dept_name=dname), f"Link {slug} to Wave department {dname}")
                    st.session_state.pop(f"wpv::{slug}", None)
                    st.session_state.pop(f"contacts::{id(client)}::{dn}", None)
                    st.session_state["wave_done"] = (f"Linked to {dname}. Phone book +{len(pv['to_book'])}; Wave: {r['added']} added, "
                                                     f"{r['updated']} updated, {r['removed']} tidied.", errs + r["errors"])
                    st.rerun()
                except Exception as e:
                    st.error(f"Couldn't link: {e}")
    if st.session_state.get("wave_done"):
        msg, errs = st.session_state.pop("wave_done")
        st.success(msg)
        for e in errs[:10]:
            st.caption(f"⚠ {e}")


def phone_setup_panel(slug: str, admin: bool, key: str):
    """Yealink / Grandstream LDAP settings for one customer. Customers never see the LDAP password."""
    t = tenants().get(slug, {})
    pid = tenant_pbx(slug)
    dept_mode = bool(t.get("wave_only"))
    if dept_mode and not t.get("wave_dept_name"):
        st.warning("This customer isn't linked to a department yet.")
        return
    s = ldap_settings(t.get("phonebook", slug), pid, dept=t.get("wave_dept_name") if dept_mode else None)
    label = t.get("name", slug)
    if dept_mode and admin:
        st.warning("**Hold – not for customer handsets yet.** These settings work, but the phone still logs in with the PBX's "
                   "master LDAP login, and the department filter isn't a security control (a customer could change it and see "
                   "other customers). Roll out once restricted per-customer LDAP logins are sorted.")
    if admin:
        st.caption(f"Phone system: {pbx_label(pid)}")
        show_pw = st.toggle("Show LDAP password", value=False, key=f"{key}::pw") if s["password"] else False
        pw_txt = s["password"] if show_pw else ("•••••••• (LDAP root password)" if s["password"]
                                                else "LDAP Root Password from this PBX's LDAP Server page")
        pw_copy = s["password"] if show_pw else "<LDAP password>"
    elif not dept_mode and pbxs().get(pid, {}).get("show_ldap_password") and s["password"]:
        show_pw = True   # switched on per PBX by an admin (Phone systems tab)
        pw_txt = pw_copy = s["password"]
    else:
        show_pw = False
        b = brand_of(slug)
        pw_txt = f"Set by {b['name']} support – {support_line(b)}"
        pw_copy = f"(ask {b['name']} support)"
    tls_yl = {"STARTTLS": "LDAP TLS Start", "LDAPS": "LDAPS"}.get(str(s["tls"]).upper(), "LDAP")
    yealink = [
        ("LDAP Enable", "ON"), ("LDAP Label", label),
        ("LDAP Name Filter", s["name_filter"]), ("LDAP Number Filter", s["number_filter"]),
        ("LDAP TLS Mode", tls_yl), ("LDAP Server Address", s["host"]), ("Port", s["port"]),
        ("LDAP Username", s["user"]), ("LDAP Password", pw_txt), ("LDAP Base", s["base"]),
        ("Max Hits", "50"), ("LDAP Name Attributes", s["name_attr"]),
        ("LDAP Number Attributes", s["number_attr"]), ("LDAP Display Name", s["display"]),
        ("Protocol", "Version 3"), ("LDAP Lookup for Incoming Call", "ON"),
    ]
    grandstream = [
        ("Connection Mode", s["tls"]), ("Server Address", s["host"]), ("Port", s["port"]),
        ("Base DN", s["base"]), ("User Name", s["user"]), ("Password", pw_txt),
        ("LDAP Number Filter", s["number_filter"]), ("LDAP Name Filter", s["name_filter"]),
        ("LDAP Version", "Version 3"), ("LDAP Name Attributes", s["name_attr"]),
        ("LDAP Number Attributes", s["number_attr"]), ("LDAP Displaying Name Attributes", "CallerIDName"),
        ("Max Hits", "50"), ("LDAP Lookup for Incoming Call", "Yes"),
    ]

    dp750 = [
        ("LDAP Protocol", s["tls"]), ("Server Address", s["host"]), ("Port", s["port"]),
        ("Base DN", s["base"]), ("User Name", s["user"]), ("Password", pw_txt),
        ("First Name Attribute", "CallerIDName"), ("Last Name Attribute", "LastName"),
        ("Work Number Attribute", "AccountNumber"), ("Mobile Number Attribute", "MobileNumber"),
        ("Home Number Attribute", "HomeNumber"),
        ("LDAP Filter", "(AccountNumber=*)"),
        ("LDAP Name Attributes", s["name_attr"]), ("LDAP Number Attributes", s["number_attr"]),
        ("LDAP Name Filter", s["name_filter"]), ("LDAP Number Filter", s["number_filter"]),
        ("LDAP Display Name", s["display"]), ("LDAP Version", "Version 3"),
        ("Max. Hits", "50"), ("Search Timeout", "30"), ("LDAP Lookup", "Incoming and outgoing calls"),
    ]

    def as_text(rows):
        return "\n".join(f"{k}: {pw_copy if k in ('LDAP Password', 'Password') else v}" for k, v in rows)

    names_ = ["Yealink", "Grandstream GRP26", "Grandstream DP750 / DP752 (DECT)"] + (["Grandstream download (XML)"] if admin else [])
    tabs_ = st.tabs(names_)
    ty, tg, td = tabs_[:3]
    if admin:
        with tabs_[3]:
            phone_download_panel(slug, key)
    with ty:
        st.caption("On the phone's web page: **Directory → LDAP**. Fill in these fields, leave anything else as it is, press Confirm.")
        settings_table(yealink)
        st.caption("Then **Directory → Settings**: move LDAP into the enabled Directory list and into *Search Source List in Dialing*.")
        with st.expander("Copy all as text"):
            st.code(as_text(yealink), language="text")
        if admin:
            with st.expander("Yealink auto-provisioning (.cfg) lines"):
                st.code("\n".join([
                    "ldap.enable = 1", f"ldap.name_filter = {s['name_filter']}", f"ldap.number_filter = {s['number_filter']}",
                    f"ldap.tls_mode = {TLS_YEALINK.get(str(s['tls']).upper(), 0)}", f"ldap.host = {s['host']}", f"ldap.port = {s['port']}",
                    f"ldap.base = {s['base']}", f"ldap.user = {s['user']}", f"ldap.password = {pw_copy}",
                    "ldap.max_hits = 50", f"ldap.name_attr = {s['name_attr']}", f"ldap.numb_attr = {s['number_attr']}",
                    f"ldap.display_name = {s['display']}", "ldap.version = 3", "ldap.call_in_lookup = 1", "ldap.ldap_sort = 1",
                ]), language="ini")
    with tg:
        st.caption("On the phone's web page: **Phonebook → LDAP**. Fill in these fields and Save & Apply.")
        settings_table(grandstream)
        with st.expander("Copy all as text"):
            st.code(as_text(grandstream), language="text")
    with td:
        st.caption("On the **DP750/DP752 base station's** web page: **Phonebook → Global Phonebook LDAP Settings**. "
                   "The DP720 handsets search through the base. Needs base firmware 1.0.2.16 or later.")
        settings_table(dp750)
        st.caption("Easy to miss on the DP750: **User Name and Password must be filled in** (these PBXs don't allow anonymous "
                   "LDAP), and the **Server Address is just the IP** – no ldap:// in front, no port on the end. "
                   "After saving, reboot the base, then on a handset: Menu → Phonebook → LDAP → search.")
        with st.expander("Copy all as text"):
            st.code(as_text(dp750), language="text")
    if str(s["tls"]).upper() in ("STARTTLS", "LDAPS"):
        st.caption("Encrypted LDAP: the PBX uses our private certificate (SY Comms GCC6010 Private CA). If a phone won't connect "
                   "with encryption on, upload that CA certificate to the phone's trusted certificates first. Grandstream "
                   "phones that don't offer StartTLS: use LDAP until we've tested them.")
    if admin and dept_mode:
        render_html(f'<div class="pe-note">Department method: every customer shares the Base <code>ou=pbx,dc=pbx,dc=com</code> '
                    f'and the phone only searches department <b>{esc(s["dept"])}</b> (their Wave contacts plus their own '
                    'extensions). Never send a customer the LDAP password.</div>')
    elif admin:
        render_html('<div class="pe-note">The <b>Base</b> keeps customers apart – each phone only searches its own '
                    '<code>ou=…</code>. Never give a customer\'s phone <code>dc=pbx,dc=com</code> or <code>ou=pbx</code> '
                    '(that shows every tenant). The LDAP password is the PBX\'s master LDAP login – it is never shown in '
                    'the customer portal. Phones on the PBX\'s own LAN can use its LAN address instead.</div>')
    else:
        render_html(f'<div class="pe-note">Searching on the phone: Directory → <b>{esc(label)}</b> → type part of a name, '
                    'company or number. Incoming calls from numbers in your phone book show the contact\'s name.</div>')



# ============================================================ desk-phone XML phone books (download)
def phone_files_url() -> str:
    try:
        return str((store_data()[0] or {}).get("phones", {}).get("url", "")).strip().rstrip("/")
    except Exception:
        return ""


def _phone_host(url: str) -> str:
    return re.sub(r"^https?://", "", url or "").rstrip("/")


def tenant_contacts(slug: str) -> list[dict]:
    """The customer's current contact list, straight from the PBX (department or phone book)."""
    t = tenants().get(slug, {})
    client = get_client(tenant_pbx(slug))
    if t.get("wave_only") and t.get("wave_dept_id"):
        seen, out = set(), []
        for w in client.list_external(int(t["wave_dept_id"])):
            c = wv.from_wave(w)
            if c["accountnumber"] and c["accountnumber"] not in seen:
                seen.add(c["accountnumber"])
                out.append(c)
        return out
    return client.list_contacts(dn_for(t.get("phonebook", slug)))


def write_phone_file(slug: str, contacts=None) -> int | None:
    """Rewrite phones/<slug>.xml if this customer has desk-phone downloads on. Returns the contact count."""
    t = tenants().get(slug, {})
    stor = get_store()
    if not (stor and t.get("xml_on")):
        return None
    contacts = tenant_contacts(slug) if contacts is None else contacts
    xml = pb.to_grandstream_xml(contacts, group=t.get("name", slug))
    stor.put_file(f"phones/{slug}.xml", xml, f"Desk-phone phone book for {slug}")
    stor.put_file(f"phones/{slug}.yealink.xml", pb.to_yealink_xml(contacts), f"Desk-phone phone book for {slug} (Yealink)")
    return xml.count("<Contact>")


def set_phone_login(slug: str, on: bool) -> str | None:
    """Create (or replace) / remove the customer's desk-phone download login. Returns the new password."""
    stor = get_store()
    raw = stor.get_file("phones/index.json")
    idx = json.loads(raw) if raw else {}
    pw = None
    if on:
        pw = generate_password(16)
        idx[slug] = {"h": hashlib.sha256(f"{slug}:{pw}".encode()).hexdigest(), "since": time.strftime("%Y-%m-%d")}
        enc = stor.crypto.enc(pw)
        save(lambda d: d["tenants"][slug].update(xml_on=True, xml_pw=enc), f"Desk-phone download login for {slug}")
    else:
        idx.pop(slug, None)
        save(lambda d: [d["tenants"][slug].pop(k, None) for k in ("xml_on", "xml_pw", "xml_show")], f"Desk-phone downloads off for {slug}")
        stor.delete_file(f"phones/{slug}.xml", f"Remove desk-phone phone book for {slug}")
        stor.delete_file(f"phones/{slug}.yealink.xml", f"Remove desk-phone phone book for {slug} (Yealink)")
    stor.put_file("phones/index.json", json.dumps(idx, indent=2, sort_keys=True), f"Desk-phone logins ({slug})")
    return pw



def download_rows(slug: str, pw: str):
    base = phone_files_url()
    host = _phone_host(base)
    gs = [("Phonebook XML Download", "HTTPS"), ("HTTP/HTTPS User Name", slug), ("HTTP/HTTPS Password", pw),
          ("Phonebook XML Path / Download Server", f"{host}/{slug}"), ("Phonebook Download Interval", "2 hours (120 min)"),
          ("Remove Manually-edited Entries on Download", "Yes")]
    yl = [("Remote URL", f"{base}/{slug}/{pw}/yealink.xml"), ("Display Name", tenants().get(slug, {}).get("name", slug)),
          ("Incoming/Outgoing Call Lookup", "ON"), ("Update Time Interval (Seconds)", "7200")]
    return gs, yl


def show_download_settings(slug: str, pw: str, key: str):
    gs, yl = download_rows(slug, pw)
    tg, ty = st.tabs(["Grandstream", "Yealink"])
    with tg:
        st.caption("Phone web page → **Phonebook → Phonebook Management**. Fill these in, Save & Apply, then press **Download** once.")
        settings_table(gs)
    with ty:
        st.caption("Phone web page → **Directory → Remote Phone Book** → line 1. Fill these in and press **Confirm**. "
                   "(Yealink has no login box, so the password is part of the address – treat the address like a password.)")
        settings_table(yl)


def customer_download_settings(slug: str):
    """Customer's own view of their phone's download settings (only when admin allows it)."""
    t = tenants().get(slug, {})
    stor = get_store()
    base = phone_files_url()
    try:
        pw = stor.crypto.dec(t.get("xml_pw", "")) if stor else ""
    except Exception:
        pw = ""
    if not (base and pw):
        st.caption("Ask support for your desk-phone settings.")
        return
    show_download_settings(slug, pw, key=f"cust::{slug}")
    st.caption("These settings only open your own phone book – keep them to yourself.")


def refresh_phone_files_for_depts(pid, dept_ids):
    """After contacts are changed directly in a department, rebuild the desk-phone file of any customer using it."""
    done = []
    for s_, t_ in tenants().items():
        if tenant_pbx(s_) == pid and t_.get("xml_on") and t_.get("wave_dept_id") and int(t_["wave_dept_id"]) in {int(d) for d in dept_ids}:
            try:
                write_phone_file(s_)
                done.append(t_.get("name", s_))
            except Exception:
                pass
    return done


def convert_to_downloads(slug: str) -> str:
    """Old LDAP phone book → department (Wave) contacts + desk-phone downloads. The old ou=… book is left on the PBX."""
    t = tenants().get(slug, {})
    pid = tenant_pbx(slug)
    client = get_client(pid)
    msgs = []
    if not t.get("wave_only"):
        contacts = client.list_contacts(dn_for(t.get("phonebook", slug)))
        dept_id, dept_name = t.get("wave_dept_id"), t.get("wave_dept_name")
        if not dept_id:
            want = wv.dept_name_for(t.get("name", slug))
            existing = next((d for d in client.list_departments() if d["id"] != 1
                             and re.sub(r"[^a-z0-9]", "", d["name"].lower()) == re.sub(r"[^a-z0-9]", "", want.lower())), None)
            dept_id = existing["id"] if existing else client.add_department(want, 3, 1)
            dept_name = existing["name"] if existing else want
            msgs.append(f"department {dept_name} {'linked' if existing else 'created'}")
        r = wv.sync(client, int(dept_id), contacts)
        _apply_if(pid, client)
        msgs.append(f"{len(contacts)} contacts copied into their Wave contacts ({r['added']} new, {r['updated']} updated)")
        save(lambda d: d["tenants"][slug].update(wave_only=True, wave_dept_id=int(dept_id), wave_dept_name=dept_name),
             f"Convert {slug} to Wave + desk-phone downloads")
    if phone_files_url():
        if not tenants().get(slug, {}).get("xml_on"):
            set_phone_login(slug, True)
        n = write_phone_file(slug)
        msgs.append(f"desk-phone file ready ({n} contacts)")
    else:
        msgs.append("set up the download service address (Desk phones tab) to finish")
    return "; ".join(msgs)

def phone_download_panel(slug: str, key: str):
    """Admin: settings for the phone's 'Phonebook XML Download' – each customer gets their own login."""
    t = tenants().get(slug, {})
    stor = get_store()
    base = phone_files_url()
    st.caption("The phones download this customer's own phone book (their Wave contacts) every 2 hours, with a login that only "
               "opens this customer's file.")
    if not stor:
        st.warning("Needs the data store.")
        return
    if not base:
        st.info("Set up the download service once (see **How to → Desk-phone downloads**), then paste its address here.")
        u = st.text_input("Download service address", placeholder="https://phonebook.sycomms.workers.dev", key=f"pfu::{key}")
        if st.button("Save address", key=f"pfus::{key}", disabled=not u.strip().startswith("https://")):
            save(lambda d: d.setdefault("phones", {}).update(url=u.strip().rstrip("/")), "Desk-phone download service address")
            st.rerun()
        return
    if t.get("_src") != "store":
        st.caption("This customer is set in Secrets – move them to the data store to use downloads.")
        return
    if st.session_state.get(f"pfmsg::{slug}") and not t.get("xml_on"):
        st.error(st.session_state.pop(f"pfmsg::{slug}"))
    if not t.get("xml_on"):
        if st.button("Turn on desk-phone downloads for this customer", type="primary", key=f"pfon::{key}"):
            try:
                with st.spinner("Creating their login and phone book file…"):
                    set_phone_login(slug, True)
                    n = write_phone_file(slug)
                st.session_state[f"pfmsg::{slug}"] = f"Done – {n} contacts in their phone book file."
            except Exception as e:
                st.session_state[f"pfmsg::{slug}"] = f"Couldn't finish turning on downloads: {e}"
            st.rerun()
        return
    if st.session_state.get(f"pfmsg::{slug}"):
        st.success(st.session_state.pop(f"pfmsg::{slug}"))
    try:
        pw = stor.crypto.dec(t.get("xml_pw", ""))
    except Exception:
        pw = ""
    host = _phone_host(base)
    show_download_settings(slug, pw or "(press New password)", key=key)
    st.caption(f"Test in a browser: {base}/{slug}/phonebook.xml – log in as **{slug}** with the password above.")
    show = st.toggle("Show these settings in the customer's portal (so they can set up their own phones)",
                     value=bool(t.get("xml_show")), key=f"pfshow::{key}")
    if show != bool(t.get("xml_show")):
        save(lambda d: d["tenants"][slug].update(xml_show=show), f"Customer can see desk-phone settings: {slug} = {show}")
        st.rerun()
    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("Update their file now", key=f"pfup::{key}", **FULL_WIDTH):
            try:
                n = write_phone_file(slug)
                st.session_state[f"pfmsg::{slug}"] = f"Phone book file updated – {n} contacts. Phones pick it up on their next download."
            except Exception as e:
                st.session_state[f"pfmsg::{slug}"] = f"Couldn't update the file: {e}"
            st.rerun()
    with c2:
        if st.button("New password", key=f"pfpw::{key}", help="Old password stops working – update the phones", **FULL_WIDTH):
            set_phone_login(slug, True)
            st.session_state[f"pfmsg::{slug}"] = "New password set – update it on their phones."
            st.rerun()
    with c3:
        if st.button("Turn off", key=f"pfoff::{key}", **FULL_WIDTH):
            set_phone_login(slug, False)
            st.rerun()


def _bump_status():
    st.session_state["status_gen"] = st.session_state.get("status_gen", 0) + 1


def _once(key, render):
    """Show something (e.g. a new password) until the admin clicks Done."""
    info = st.session_state.get(key)
    if info:
        render(info)
        if st.button("Done – I've copied this", key=f"done::{key}"):
            st.session_state.pop(key, None)
            st.rerun()



def welcome_pack_button(login: str, pw: str, key: str):
    """Download a branded 2-page welcome pack with the customer's login (and, optionally, their desk-phone settings)."""
    t = tenants().get(login, {})
    b = brand_of(login)
    desk = None
    if t.get("xml_on") and phone_files_url():
        if st.checkbox("Include desk-phone settings (for customers who set up their own phones)", key=f"{key}::desk"):
            try:
                xml_pw = get_store().crypto.dec(t.get("xml_pw", ""))
                desk = download_rows(login, xml_pw)
            except Exception:
                st.caption("Couldn't read their desk-phone settings – press New password on the Desk phones tab.")
    try:
        pdf = welcome.build_pdf(company=t.get("name", login), brand=b, login=login, password=pw,
                                link=login_link(b.get("key", "sycomms")), desk_rows=desk, wave=True)
        st.download_button("⬇ Download welcome pack (PDF)", pdf, type="primary", key=f"{key}::dl",
                           file_name=f"Welcome pack - {re.sub(r'[^A-Za-z0-9 ._-]', '', t.get('name', login)).strip() or login}.pdf",
                           mime="application/pdf")
    except Exception as e:
        st.caption(f"Couldn't build the welcome pack: {e}")

def _login_card(info):
    st.success(info["title"])
    st.markdown("**Send these to the customer** (the password is only shown now):" if info.get("customer", True)
                else "**Give these to your colleague** (the password is only shown now):")
    st.code(f"{info.get('brand_name', 'Phone Book Manager')} phone book: {info.get('link') or app_url()}\n"
            f"Username: {info['login']}\nPassword: {info['pw']}", language="text")
    if info.get("customer", True) and info.get("login"):
        welcome_pack_button(info["login"], info["pw"], key=f"wp::{info['login']}")
    if info.get("snippet"):
        st.markdown("**Add this to Secrets** (no data store set up yet), then save:")
        st.code(info["snippet"], language="toml")


HOW_TO = """
#### How contacts work now (department method)
Each customer has **one contact list**: the PBX's Company Contacts in their own (sub-)department.
- **Wave** shows it automatically – department Contact Privileges keep customers apart.
- **Desk phones** read the same contacts from the PBX's LDAP (Base `ou=pbx,dc=pbx,dc=com`) with a filter on their department,
  e.g. `(&(Department=Rehal)(CallerIDName=%))` – their own extensions come back too.
- Customers update it themselves in this app (CSV upload or edit), and that's the only import needed.

#### Add a new phone system (PBX)
1. Check you can sign in to the PBX web page and note the **username and password** – that web login is all the app needs.
2. On the PBX: **System Settings → LDAP Server**: *Enable LDAP Server* ticked; **LDAP Phonebook → LDAP Settings → Display LDAP Contacts on Wave: OFF**.
3. Here: **Phone systems → Add a phone system** → name, WAN IP, web login, LDAP root password → **Test & save**.
4. If it fails with *wrong username or password*, stop and check – repeated failures can lock the PBX login.

#### Add a customer
1. **Add customer** → phone system → brand → company name. Leave *Department method* and *Company department with a sub-department* on.
2. Check the two names (e.g. `Rehal_Autohaus` → `Rehal`). The sub-department name is what the desk phones filter on, so it must be unique on that PBX.
3. Type their extensions (e.g. `1015-1018`) – they're moved into the sub-department.
4. **Create customer** – the app creates both departments with *Department & Sub-Department Contacts*, moves the extensions,
   applies changes and gives you a login to send the customer.

#### Customers already on the PBX (no login yet)
**Departments** tab → pick the PBX → check the table (⚠ = can see other customers or sits in the top level) →
tick the ones to bring in → **Bring into the app**. They arrive admin-managed (no login). Press **Reset password** on the
Customers tab when you want to give them a login.

#### Customers on the old method (their own ou=… phone book)
Customers → pick them → Wave contacts → **Switch to the department method**. Their contacts are copied into the department;
the old phone book is left on the PBX until their phones are re-pointed, then delete it on the PBX.

#### Set up the customer's phones – ON HOLD for shared PBXs
The settings are on **Phone settings** (Yealink / GRP26 / DP750 tabs, StartTLS on port 389). Don't roll them out to customer
handsets on a shared PBX until restricted per-customer LDAP logins are sorted – today a phone must use the master LDAP login,
and the filter isn't a security control.

#### Desk-phone downloads (Grandstream XML phone book) – one-time setup
Each customer's phones download their own phone book file every 2 hours with their own login – no master LDAP password on the phone.
1. **GitHub:** create a fine-grained token, *Only select repositories → Phonebook-Data*, permission **Contents: Read-only**.
2. **Cloudflare** (free account): Workers & Pages → Create → Worker → name it e.g. `phonebook` → Deploy → **Edit code** →
   paste all of `phonebook-worker.js` → Deploy.
3. Worker → Settings → Variables and Secrets: add **GITHUB_TOKEN** (type *Secret*, the token from step 1) and **REPO** (*Text*,
   `SYComms/Phonebook-Data`) → Deploy.
4. Here: Desk phones → pick a customer → paste the worker's address
   (e.g. `https://phonebook.<your-account>.workers.dev`) → Save.

**Per customer:** downloads switch on automatically when you add a customer (or press **Turn on desk-phone downloads** on the
Desk phones tab). Type the Grandstream or Yealink settings shown into the phone. Old LDAP customers: Customers → pick them →
**Convert to Wave + desk-phone downloads**. Their file updates automatically
every time they publish changes; **Update their file now** after any change made directly on the PBX.

#### When a customer forgets their password
**Customers** → pick them → **Reset password** → send them the new one.

#### Golden rules
- Never give a customer the LDAP root password, and never switch on *Show LDAP password to customers* on a shared PBX.
- Never switch on *Display LDAP Contacts on Wave* on a shared PBX.
- Never send LDAP logins over an unencrypted connection; rotate any password exposed during testing.
"""



# ============================================================ Wave contacts tab (admin)
POLICY_NAMES = {1: "All contacts", 3: "Department & Sub-Department Contacts"}


def _wave_snapshot(pid, force=False):
    key = f"wavesnap::{pid}"
    if force or key not in st.session_state:
        cl = get_client(pid)
        st.session_state[key] = {"depts": cl.list_departments(), "users": cl.list_extension_users(),
                                 "ext": cl.list_external(), "at": time.strftime("%H:%M:%S")}
    return st.session_state[key]


def _dept_tools(depts):
    dm = {d["id"]: d for d in depts}
    kids = {}
    for d in depts:
        kids.setdefault(d["father_id"], []).append(d["id"])

    def subtree(i):
        out = [i]
        for k in kids.get(i, []):
            out += subtree(k)
        return out

    def path(i):
        names, j, guard = [], i, 0
        while j in dm and j != 1 and guard < 10:
            names.append(dm[j]["name"])
            j, guard = dm[j]["father_id"], guard + 1
        return " → ".join(reversed(names)) or dm.get(i, {}).get("name", "?")

    def company(i):
        """Top-level department under Enterprise that this one sits in."""
        j, guard = i, 0
        while j in dm and dm[j]["father_id"] not in (0, 1) and guard < 10:
            j, guard = dm[j]["father_id"], guard + 1
        return j

    return dm, subtree, path, company


def _ext_row(w, path):
    return {"Where": f"Wave · {path(int(w.get('department_id') or 0))}",
            "Name": (w.get("fullname") or " ".join(x for x in (w.get("first_name"), w.get("last_name")) if x)).strip(),
            "Number": w.get("phone_number") or "", "Other number": w.get("family_number") or "",
            "Email": w.get("email") or "", "Note": w.get("comment") or "",
            "_id": int(w.get("user_id") or 0), "_dn": "", "_dept": int(w.get("department_id") or 0)}


def wave_tab(ps, status, ts):
    with st.container(key="card-wave"):
        section_header("W", "Wave & contacts", "Find any contact on a PBX, check what an extension can see, and manage department contacts")
        online_ps = [p for p in ps if status[p][0]]
        if not online_ps:
            st.caption("No phone systems online.")
            return
        a, b = columns([3, 1])
        with a:
            pid = st.selectbox("Phone system", online_ps, format_func=pbx_label, key="wv_pbx")
        with b:
            force = st.button("↻ Re-read from the PBX", key="wv_reload", **FULL_WIDTH)
        client = get_client(pid)
        try:
            snap = _wave_snapshot(pid, force)
        except Exception as e:
            st.error(f"Couldn't read the PBX: {e}")
            return
        st.caption(f"Read from the PBX at {snap['at']}.")
        depts, users, ext = snap["depts"], snap["users"], snap["ext"]
        dm, subtree, path, company = _dept_tools(depts)
        owner = {int(t.get("wave_dept_id")): s for s, t in ts.items() if tenant_pbx(s) == pid and t.get("wave_dept_id")}

        t1, t2, t3 = st.tabs(["Find a contact", "What can an extension see?", "Edit a department's contacts"])

        # ---- 1. search everywhere
        with t1:
            st.caption("Searches every department's Company Contacts (what Wave shows)"
                       " – and, if ticked, every desk-phone phone book on this PBX. Use it to track down contacts in the wrong place.")
            q1, q2 = columns([3, 1])
            with q1:
                q = st.text_input("Name, company, number or email", key="wv_q", placeholder="e.g. Signspeed or 01608").strip()
            with q2:
                inc_books = st.checkbox("Include desk-phone phone books", key="wv_books")
            if q:
                ql = q.lower()
                qn = re.sub(r"\D", "", q)
                def hit(vals):
                    txt = " ".join(str(v or "") for v in vals).lower()
                    return ql in txt or (len(qn) >= 4 and qn in re.sub(r"\D", "", txt))
                rows = [_ext_row(w, path) for w in ext
                        if hit([w.get("fullname"), w.get("first_name"), w.get("last_name"), w.get("phone_number"),
                                w.get("family_number"), w.get("email"), w.get("comment")])]
                if inc_books:
                    for dn in [d for d in status[pid][1] if d not in PROTECTED_DNS]:
                        try:
                            for c in client.list_contacts(dn):
                                if hit(c.values()):
                                    rows.append({"Where": f"Phone book · {dn.split(',')[0][3:]}", "Name": c.get("calleridname", ""),
                                                 "Number": c.get("accountnumber", ""), "Other number": c.get("mobilenumber", ""),
                                                 "Email": c.get("email", ""), "Note": c.get("department", ""), "_id": 0, "_dn": dn, "_dept": 0})
                        except Exception as e:
                            st.caption(f"⚠ {dn}: {e}")
                if not rows:
                    st.info(f"Nothing matching “{q}” on this PBX.")
                else:
                    df = pd.DataFrame(rows)
                    by = df.groupby("Where").size().to_dict()
                    st.markdown(f"**{len(rows)} match(es)** – " + " · ".join(f"{k}: {v}" for k, v in by.items()))
                    ev = st.dataframe(df.drop(columns=["_id", "_dn"]), hide_index=True, on_select="rerun",
                                      selection_mode="multi-row", key=f"wv_hits::{q}::{inc_books}::{snap['at']}",
                                      height=min(520, 38 + 35 * len(rows)), **_stretch())
                    sel = [rows[i] for i in (ev.selection.rows if ev else [])]
                    st.caption("Tick rows to remove them. Removing takes them off the PBX for good (Wave and desk phones).")
                    if sel:
                        sure = st.checkbox(f"Yes – permanently remove these {len(sel)} contact(s) from the PBX", key="wv_del_ok")
                        if st.button(f"Remove {len(sel)} selected", type="primary", disabled=not sure, key="wv_del"):
                            done, errs = 0, []
                            ids = [r["_id"] for r in sel if r["_id"]]
                            try:
                                if ids:
                                    client.delete_external(ids)
                                    done += len(ids)
                            except Exception as e:
                                errs.append(str(e))
                            for r in sel:
                                if r["_dn"]:
                                    try:
                                        client.delete_contact(r["_dn"], r["Number"])
                                        done += 1
                                    except Exception as e:
                                        errs.append(f"{r['Name']}: {e}")
                            for dn in {r["_dn"] for r in sel if r["_dn"]}:
                                try:
                                    client.refresh_phonebook(dn)
                                except Exception:
                                    pass
                            _apply_if(pid, client)
                            files = refresh_phone_files_for_depts(pid, {r["_dept"] for r in sel if r.get("_dept")})
                            dns = {r["_dn"].lower() for r in sel if r["_dn"]}
                            for s_, t_ in tenants().items():
                                if (tenant_pbx(s_) == pid and t_.get("xml_on") and not t_.get("wave_only")
                                        and dn_for(t_.get("phonebook", s_)).lower() in dns):
                                    try:
                                        write_phone_file(s_)
                                        files.append(t_.get("name", s_))
                                    except Exception:
                                        pass
                            st.session_state["wv_msg"] = (f"Removed {done} contact(s)."
                                                          + (f" Desk-phone file updated for {', '.join(sorted(set(files)))}." if files else ""), errs)
                            st.session_state.pop(f"wavesnap::{pid}", None)
                            st.session_state.pop("wv_del_ok", None)
                            st.rerun()
            if st.session_state.get("wv_msg"):
                msg, errs = st.session_state.pop("wv_msg")
                st.success(msg)
                for e in errs[:10]:
                    st.caption(f"⚠ {e}")

        # ---- 2. extension visibility
        with t2:
            st.caption("Works out which Company Contacts an extension's Wave app is allowed to see, from its department's "
                       "Contact Privileges.")
            x = st.text_input("Extension", key="wv_x", placeholder="e.g. 5004").strip()
            if x:
                u = next((u for u in users if u["extension"] == x), None)
                if not u:
                    st.warning(f"Extension {x} isn't on this PBX.")
                else:
                    d = dm.get(u["department_id"])
                    pol = d["policy_id"] if d else 0
                    try:
                        us = client.user_contact_settings(x)
                    except Exception:
                        us = {"policy_id": 0, "in_contacts": u.get("in_contacts", True)}
                    u = {**u, "in_contacts": us["in_contacts"]}
                    own = us["policy_id"]
                    if own:
                        st.caption(f"This extension has its own Contact View Privileges (**{POLICY_NAMES.get(own, f'policy {own}')}**) "
                                   "instead of 'Same as Department' – that's what's used below.")
                        pol = own
                    if not u.get("in_contacts", True):
                        st.error(f"⚠ Extension {x} isn't synced to contacts. Wave can ignore its department and show it every "
                                 "customer's contacts, whatever the checks below say. Fix: edit the extension on the PBX, switch on "
                                 "its sync-to-contacts option, give it a display name, save and Apply Changes – then clear Wave's "
                                 "data on the phone and log in again.")
                    if not d:
                        st.warning("Its department couldn't be found.")
                    else:
                        if pol == 1 or (d["id"] == 1 and pol != 3):
                            vis = [dd["id"] for dd in depts]
                        elif pol == 3:
                            vis = subtree(d["id"])
                        else:
                            vis = [d["id"]]
                        home = company(d["id"])
                        mine = set(subtree(home)) if home != 1 else set()
                        others = [i for i in vis if i not in mine and i != 1]
                        n_vis = sum(1 for w in ext if int(w.get("department_id") or 0) in vis)
                        st.markdown(f"**{x} {u.get('name', '')}** is in **{path(d['id']) if d['id'] != 1 else 'the top level (Enterprise)'}** · "
                                    f"Contact Privileges: **{POLICY_NAMES.get(pol, f'policy {pol}')}**{' (extension override)' if own else ''} · "
                                    f"can see **{n_vis}** Company Contacts in {len(vis)} department(s).")
                        if others:
                            leak = {}
                            for w in ext:
                                i = int(w.get("department_id") or 0)
                                if i in others:
                                    leak[path(i)] = leak.get(path(i), 0) + 1
                            st.error("⚠ This extension can see other customers' contacts: "
                                     + ", ".join(f"{k} ({v})" for k, v in sorted(leak.items())) if leak else
                                     "⚠ This extension can see other customers' departments (none have contacts right now).")
                            st.caption("Fix: move the extension into its own customer's (sub-)department, or set its department's "
                                       "Contact Privileges to 'Department & Sub-Department Contacts'.")
                        else:
                            st.success("On the PBX side this extension only sees its own company's contacts.")
                        show_df(pd.DataFrame([{"Department": path(i), "Company Contacts": sum(1 for w in ext if int(w.get("department_id") or 0) == i),
                                               "Customer in app": ts[owner[i]].get("name", owner[i]) if i in owner else "—"}
                                              for i in vis if i != 1]), height=min(400, 38 + 35 * len(vis)))
                with st.expander("Still seeing contacts that shouldn't be there? Check these too"):
                    st.markdown(
                        "- **Display LDAP Contacts on Wave** must be OFF: *System Settings → LDAP Server → LDAP Phonebook → "
                        "LDAP Settings*. If it's on, Wave shows every desk-phone phone book on the PBX.\n"
                        "- **Personal contacts in Wave**: contacts a user added or imported themselves live in their own Wave "
                        "account, not in Company Contacts – remove them in the Wave app (or the user portal).\n"
                        "- **Wave cache**: after changes, sign out of Wave and back in (or clear the app's data) so it re-downloads.\n"
                        "- **Desk phone local phonebook**: contacts downloaded or typed into the handset stay there until "
                        "deleted on the phone itself.\n"
                        "- Use **Find a contact** (tick *Include desk-phone phone books*) to check the contacts aren't stored "
                        "in this customer's department or phone book.")

        # ---- 3. edit a department's contacts
        with t3:
            st.caption("For any department – including Wave-only customers with no login. Changes go straight to the PBX.")
            choices = [d["id"] for d in sorted(depts, key=lambda d: path(d["id"]).lower()) if d["id"] != 1]
            if not choices:
                st.caption("No departments.")
                return
            fq = st.text_input("Find a department", key="wv_dq", placeholder="Type part of the name").strip().lower()
            shown = [i for i in choices if fq in path(i).lower() or (i in owner and fq in ts[owner[i]].get("name", "").lower())] or choices
            dep = st.selectbox("Department", shown, key="wv_dep",
                               format_func=lambda i: path(i) + (f"  ·  {ts[owner[i]].get('name', owner[i])}" if i in owner else "")
                               + f"  ·  {sum(1 for w in ext if int(w.get('department_id') or 0) == i)} contacts")
            if dep in owner:
                o = owner[dep]
                if not ts[o].get("wave_only"):
                    st.warning(f"This department belongs to **{ts[o].get('name', o)}**, who uses a separate phone book – edit their "
                               "phone book instead (it overwrites this department every time they publish).")
                if st.button(f"Open {ts[o].get('name', o)}'s contacts as the customer sees them", key="wv_open"):
                    st.session_state["admin_as"] = o
                    st.rerun()
            rows = [w for w in ext if int(w.get("department_id") or 0) == dep]
            base = pd.DataFrame([{"First name": w.get("first_name") or "", "Last name": w.get("last_name") or "",
                                  "Number": w.get("phone_number") or "", "Other number": w.get("family_number") or "",
                                  "Email": w.get("email") or "", "Note": w.get("comment") or "", "id": int(w.get("user_id") or 0)}
                                 for w in rows],
                                columns=["First name", "Last name", "Number", "Other number", "Email", "Note", "id"])
            ed = st.data_editor(base, key=f"wv_ed::{dep}::{snap['at']}", num_rows="dynamic", hide_index=True,
                                disabled=["id"], column_config={"id": None}, **_stretch())
            if st.button("Save changes to the PBX", type="primary", key="wv_save"):
                old = {int(r["id"]): r for _, r in base.iterrows()}
                keep, add, upd, bad = set(), [], [], []
                for _, r in ed.iterrows():
                    num = pb.clean_number(str(r.get("Number") or ""))
                    if not num:
                        if any(str(r.get(c) or "").strip() for c in ("First name", "Last name", "Email")):
                            bad.append(str(r.get("First name") or "?"))
                        continue
                    w = {"phone_number": num, "first_name": str(r.get("First name") or "").strip() or num,
                         "last_name": str(r.get("Last name") or "").strip(), "email": str(r.get("Email") or "").strip(),
                         "family_number": pb.clean_number(str(r.get("Other number") or "")), "fax": "",
                         "comment": str(r.get("Note") or "").strip()}
                    rid = int(r["id"]) if pd.notna(r.get("id")) and r.get("id") else 0
                    if rid in old:
                        keep.add(rid)
                        o = old[rid]
                        if (w["phone_number"], w["first_name"], w["last_name"], w["email"], w["family_number"], w["comment"]) != (
                                pb.clean_number(str(o["Number"])), o["First name"] or pb.clean_number(str(o["Number"])), o["Last name"],
                                o["Email"], pb.clean_number(str(o["Other number"])), o["Note"]):
                            upd.append((rid, w))
                    else:
                        add.append(w)
                gone = [i for i in old if i not in keep]
                errs = []
                try:
                    if gone:
                        client.delete_external(gone)
                except Exception as e:
                    errs.append(f"remove: {e}")
                for rid, w in upd:
                    try:
                        client.update_external(rid, dep, w)
                    except Exception as e:
                        errs.append(f"{w['first_name']}: {e}")
                for w in add:
                    try:
                        client.add_external(dep, w)
                    except Exception as e:
                        errs.append(f"{w['first_name']}: {e}")
                _apply_if(pid, client)
                st.session_state.pop(f"wavesnap::{pid}", None)
                upd_files = refresh_phone_files_for_depts(pid, [dep])
                st.session_state["wv_msg3"] = (f"Saved – {len(add)} added, {len(upd)} changed, {len(gone)} removed."
                                               + (f" Desk-phone file updated for {', '.join(upd_files)}." if upd_files else "")
                                               + (f" Skipped {len(bad)} row(s) with no number." if bad else ""), errs)
                st.rerun()
            if st.session_state.get("wv_msg3"):
                msg, errs = st.session_state.pop("wv_msg3")
                st.success(msg)
                for e in errs[:10]:
                    st.caption(f"⚠ {e}")


def _stretch():
    try:
        if "width" in inspect.signature(st.dataframe).parameters:
            return {"width": "stretch"}
    except (TypeError, ValueError):
        pass
    return {"use_container_width": True}



# ============================================================ health check (all PBXs)
SEV = {"red": "🔴 Fix now", "amber": "🟠 Check", "info": "🔵 Info"}


def health_check(pid, p, ts, deep=False, progress=None):
    """Runs every contact-separation check we know about on one PBX. Returns a list of issue dicts."""
    name = p.get("name", pid)
    out = []

    def add(sev, area, item, problem, fix, kind="", **extra):
        out.append({"Severity": SEV[sev], "Phone system": name, "Area": area, "Item": item, "Problem": problem, "Fix": fix,
                    "_s": sev, "_pid": pid, "_kind": kind, **{f"_{k}": v for k, v in extra.items()}})

    client = get_client(pid)
    try:
        depts = client.list_departments()
        users = client.list_extension_users()
        ext = client.list_external()
    except Exception as e:
        add("red", "Connection", "—", f"Couldn't read this PBX: {e}", "Check it's online and the login in Phone systems is right.")
        return out
    dm, subtree, path, company = _dept_tools(depts)

    wl = client.wave_ldap_enabled()
    if wl:
        add("red", "Wave", "Display LDAP Contacts on Wave", "ON – every Wave user can see every customer's contacts",
            "System Settings → LDAP Server → LDAP Phonebook → LDAP Settings: untick, OK, Apply Changes. Then clear Wave data on phones.",
            kind="wave_ldap", link="/ucm/system-settings/ldapServer/ldapPhonebook")
    elif wl is None:
        add("amber", "Wave", "Display LDAP Contacts on Wave", "Couldn't read this setting",
            "Check it by hand: System Settings → LDAP Server → LDAP Phonebook → LDAP Settings – must be unticked.")

    for d in depts:
        if d["id"] == 1:
            continue
        if d["policy_id"] != 3:
            add("red", "Department", path(d["id"]), f"Contact Privileges is '{POLICY_NAMES.get(d['policy_id'], d['policy_id'])}' – can see other customers",
                "Department Management → edit → Contact Privileges: Department & Sub-Department Contacts.",
                kind="manual", link="/ucm/contacts/departmentManager")
        if d["name"] != d["name"].strip():
            add("amber", "Department", repr(d["name"]), "Name starts or ends with a space – desk-phone department filters won't match",
                "Department Management → edit → remove the space.", kind="manual", link="/ucm/contacts/departmentManager")
    seen = {}
    for d in depts:
        if d["id"] != 1:
            seen.setdefault(d["name"].strip().lower(), []).append(d)
    for k, ds in seen.items():
        if len(ds) > 1:
            add("amber", "Department", ds[0]["name"].strip(), f"{len(ds)} departments share this name – ambiguous for filters and imports",
                "Rename so each department name is unique.", kind="manual", link="/ucm/contacts/departmentManager")

    allowed = {str(x) for x in (p.get("root_ok") or [])}
    for u in users:
        if u["department_id"] == 1 and u["extension"] not in allowed and not p.get("skip_root_check"):
            add("red", "Extension", f"{u['extension']} {u['name']}".strip(), "In the top level (Enterprise) – sees every customer",
                "Move it into its customer's department, or mark it as ours.", kind="root_ext",
                ext=u["extension"], user_id=u["user_id"])
        if not u.get("in_contacts", True):
            add("red", "Extension", f"{u['extension']} {u['name']}".strip(), "Sync Contact is off – Wave can ignore its department",
                "Extensions → edit → tick Sync Contact, add a display name, save, Apply Changes; clear Wave data on the phone.",
                kind="manual", link=f"/ucm/extension-trunk/extension/edit/sip/{u['extension']}")
        if not u["name"].strip():
            add("amber", "Extension", u["extension"], "No display name", "Extensions → edit → First Name.",
                kind="manual", link=f"/ucm/extension-trunk/extension/edit/sip/{u['extension']}")
    if deep:
        cust = [u for u in users if u["department_id"] != 1]
        for i, u in enumerate(cust):
            if progress:
                progress(i / max(1, len(cust)), f"{name}: checking extension {u['extension']}")
            try:
                us = client.user_contact_settings(u["extension"])
            except Exception:
                continue
            if us["policy_id"] == 1:
                add("red", "Extension", f"{u['extension']} {u['name']}".strip(), "Own Contact View Privileges set to All Contacts – sees every customer",
                    "Extensions → edit → Contact Privileges: tick Same as Department, or choose Department & Sub-Department Contacts.",
                    kind="manual", link=f"/ucm/extension-trunk/extension/edit/sip/{u['extension']}")

    # the same number held by two different customers
    by_num = {}
    for w in ext:
        n = pb.clean_number(w.get("phone_number"))
        if len(n) >= 6:
            by_num.setdefault(n, set()).add(company(int(w.get("department_id") or 0)))
    shared = {n: c for n, c in by_num.items() if len(c) > 1}
    if shared:
        sample = ", ".join(f"{n} ({' / '.join(sorted(path(i) for i in c))})" for n, c in list(shared.items())[:5])
        add("info", "Contacts", f"{len(shared)} number(s)", f"Held by more than one customer, e.g. {sample}",
            "Usually fine (shared suppliers). Check any that look like one customer's data in another's list – Wave & contacts → Find a contact.")

    # app records vs PBX
    dmap_ids = {d["id"] for d in depts}
    books = set(status_books(pid))
    for s_, t_ in ts.items():
        if tenant_pbx(s_) != pid:
            continue
        if t_.get("wave_dept_id") and int(t_["wave_dept_id"]) not in dmap_ids:
            add("amber", "App", t_.get("name", s_), "Linked department no longer exists on the PBX",
                "Customers → pick them → Wave contacts → link to the right department.")
        if not t_.get("wave_only") and books and dn_for(t_.get("phonebook", s_)).lower() not in {b.lower() for b in books}:
            add("amber", "App", t_.get("name", s_), "Their desk-phone phone book is missing on the PBX",
                "Customers → pick them → check, or recreate by publishing their contacts.")
    linked = {int(t_["wave_dept_id"]) for s_, t_ in ts.items() if tenant_pbx(s_) == pid and t_.get("wave_dept_id")}
    leaves = [d for d in depts if d["id"] != 1 and not any(x["father_id"] == d["id"] for x in depts)]
    unl = [d for d in leaves if d["id"] not in linked and not any(a in linked for a in subtree(company(d["id"])))]
    if unl:
        add("info", "App", f"{len(unl)} department(s)", "Not in the app yet: " + ", ".join(path(d["id"]) for d in unl[:8]) + (" …" if len(unl) > 8 else ""),
            "Departments tab → Bring into the app (optional – lets you manage and audit them).")
    if progress:
        progress(1.0, f"{name}: done")
    return out


def status_books(pid):
    try:
        return list(pbx_status(pid)[1])
    except Exception:
        return []



def _recheck(pid, ps, ts):
    """Re-run the check for one PBX and swap its rows in the stored result."""
    res = st.session_state.get("hc_result")
    if not res:
        return
    name = ps[pid].get("name", pid)
    deep = st.session_state.get("hc_deep", True)
    res["issues"] = [x for x in res["issues"] if x.get("_pid") != pid] + health_check(pid, ps[pid], ts, deep=deep)
    res["at"] = time.strftime("%d %b %Y %H:%M")


def health_fixes(ps, ts, iss):
    fixable = [x for x in iss if x.get("_kind") in ("wave_ldap", "root_ext")]
    manual = [x for x in iss if x.get("_kind") == "manual"]
    if not fixable and not manual:
        return
    render_html('<div class="pe-section" style="margin-top:14px"><div class="badge">🔧</div><div><div class="t">Fix now</div>'
                '<div class="s">Each fix changes the phone system, so you confirm it first. The PBX is re-checked straight after.</div></div></div>')
    if st.session_state.get("hc_msg"):
        msg, ok = st.session_state.pop("hc_msg")
        (st.success if ok else st.error)(msg)

    # ---- Display LDAP Contacts on Wave
    for x in [i for i in fixable if i["_kind"] == "wave_ldap"]:
        pid = x["_pid"]
        with st.container(border=True):
            st.markdown(f"**{x['Phone system']}** – Display LDAP Contacts on Wave is **on**")
            c1, c2 = columns([2, 1])
            with c1:
                sure = st.checkbox("Turn it off and apply changes on this PBX", key=f"hcw_ok::{pid}")
            with c2:
                if st.button("Turn off", type="primary", disabled=not sure, key=f"hcw::{pid}", **FULL_WIDTH):
                    cl = get_client(pid)
                    done = False
                    try:
                        done = cl.turn_off_wave_ldap()
                        if done:
                            cl.apply_changes()
                    except Exception as e:
                        st.session_state["hc_msg"] = (f"{x['Phone system']}: couldn't change it – {e}", False)
                    if done:
                        st.session_state["hc_msg"] = (f"{x['Phone system']}: Display LDAP Contacts on Wave is now off and changes "
                                                      "applied. Ask users to clear Wave's data and log in again.", True)
                    elif "hc_msg" not in st.session_state:
                        st.session_state["hc_msg"] = (f"{x['Phone system']}: this PBX didn't accept the change from the app – turn it off "
                                                      "by hand (System Settings → LDAP Server → LDAP Phonebook → LDAP Settings).", False)
                    _recheck(pid, ps, ts)
                    st.rerun()
            link = _pbx_link(pid, x.get("_link"))
            if link:
                st.link_button("Or open it on the PBX ↗", link)

    # ---- extensions in the top level
    roots = [i for i in fixable if i["_kind"] == "root_ext"]
    for pid in sorted({i["_pid"] for i in roots}):
        mine = [i for i in roots if i["_pid"] == pid]
        try:
            depts = [d for d in get_client(pid).list_departments() if d["id"] != 1]
        except Exception as e:
            st.error(f"{ps[pid].get('name', pid)}: couldn't read departments – {e}")
            continue
        dm, subtree, path, company = _dept_tools(depts + [{"id": 1, "name": "Enterprise", "father_id": 0, "policy_id": 1, "users": 0}])
        opts = ["", "__ours__"] + [d["id"] for d in sorted(depts, key=lambda d: path(d["id"]).lower())]
        with st.container(border=True):
            st.markdown(f"**{ps[pid].get('name', pid)}** – {len(mine)} extension(s) in the top level")
            st.caption("Pick where each one belongs. *Ours* = our own engineer or service extension that's allowed to see everyone "
                       "(stops flagging it). Leave blank to skip.")
            plan = {}
            for x in mine:
                a, b = columns([1.3, 2])
                with a:
                    st.markdown(f"`{x['Item']}`")
                with b:
                    guess = next((d["id"] for d in depts if re.sub(r"[^a-z]", "", d["name"].lower())[:5]
                                  and re.sub(r"[^a-z]", "", d["name"].lower())[:5] in re.sub(r"[^a-z]", "", x["Item"].lower())), "")
                    v = st.selectbox("Move to", opts, index=opts.index(guess) if guess in opts else 0, key=f"hcr::{pid}::{x['_ext']}",
                                     label_visibility="collapsed",
                                     format_func=lambda k: "— leave for now —" if k == "" else ("Ours – allowed to see everyone"
                                                                                                if k == "__ours__" else path(k)))
                    if v:
                        plan[x["_ext"]] = (v, x["_user_id"])
            moves = {e: v for e, v in plan.items() if v[0] != "__ours__"}
            ours = [e for e, v in plan.items() if v[0] == "__ours__"]
            st.caption(f"{len(moves)} to move · {len(ours)} to mark as ours")
            sure = st.checkbox("Make these changes and apply them on the PBX", key=f"hcr_ok::{pid}", disabled=not plan)
            if st.button("Apply", type="primary", disabled=not (plan and sure), key=f"hcr_go::{pid}"):
                errs = []
                cl = get_client(pid)
                by_dept = {}
                for e, (dep, uid) in moves.items():
                    by_dept.setdefault(dep, []).append(uid)
                for dep, uids in by_dept.items():
                    try:
                        cl.move_users_to_department(uids, dep)
                    except Exception as ex:
                        errs.append(f"move to {path(dep)}: {ex}")
                if moves:
                    try:
                        cl.apply_changes()
                    except Exception as ex:
                        errs.append(f"apply: {ex}")
                if ours:
                    if ps[pid].get("_src") == "store" and get_store():
                        save(lambda d, pid=pid, ours=ours: d["pbx"][pid].update(
                            root_ok=sorted(set(d["pbx"][pid].get("root_ok") or []) | set(ours))), f"Mark top-level extensions as ours on {pid}")
                    else:
                        errs.append("couldn't mark as ours – this phone system is set in Secrets, not the data store")
                st.session_state["hc_msg"] = (f"{ps[pid].get('name', pid)}: moved {len(moves)}, marked {len(ours)} as ours."
                                              + (" Problems: " + "; ".join(errs) if errs else ""), not errs)
                st.session_state.pop(f"wavesnap::{pid}", None)
                st.session_state.pop(f"deptcache::{pid}", None)
                _bump_status()
                _recheck(pid, {**ps, **pbxs()}, ts)
                st.rerun()

    # ---- the rest: link straight to the right PBX page
    if manual:
        with st.expander(f"Fix on the PBX ({len(manual)}) – these settings can't be changed safely from the app"):
            for x in manual:
                a, b = columns([3, 1])
                with a:
                    st.markdown(f"**{x['Phone system']}** · {x['Item']} – {x['Problem']}  \n<span style='color:var(--muted)'>{x['Fix']}</span>",
                                unsafe_allow_html=True)
                with b:
                    link = _pbx_link(x["_pid"], x.get("_link"))
                    if link:
                        st.link_button("Open on PBX ↗", link, **FULL_WIDTH)
            st.caption("When you've made the changes on the PBX (and pressed Apply Changes there), run the health check again.")


def _pbx_link(pid, path_):
    if not path_:
        return None
    base = _url(pbxs().get(pid, {})).rstrip("/")
    return base + path_ if base else None


def health_tab(ps, status, ts):
    with st.container(key="card-health"):
        section_header("H", "Health check", "Runs every contact-separation check on all phone systems and lists anything to fix")
        st.caption("Read-only – nothing on any PBX is changed. Checks: Display LDAP Contacts on Wave · department privileges · "
                   "extensions in the top level · Sync Contact · missing names · duplicate/space-padded department names · "
                   "numbers held by two customers · app records vs the PBX. The deep check also reads every extension's own "
                   "Contact Privileges (slower: one request per extension).")
        a, b, c = columns([2, 1.2, 1.2])
        with a:
            pick = st.multiselect("Phone systems", list(ps), default=list(ps), format_func=pbx_label, key="hc_pbx")
        with b:
            deep = st.toggle("Deep check (extension privileges)", value=True, key="hc_deep")
        with c:
            go = st.button("Run health check", type="primary", disabled=not pick, key="hc_go", **FULL_WIDTH)
        if go:
            issues, bar = [], st.progress(0.0, "Starting…")
            for i, pid in enumerate(pick):
                def prog(f, msg, i=i):
                    bar.progress(min(1.0, (i + f) / len(pick)), msg)
                if not status[pid][0]:
                    issues.append({"Severity": SEV["red"], "Phone system": ps[pid].get("name", pid), "Area": "Connection", "Item": "—",
                                   "Problem": "Offline or login failing", "Fix": "Phone systems → Test & save.", "_s": "red"})
                    continue
                issues += health_check(pid, ps[pid], ts, deep=deep, progress=prog)
            bar.empty()
            st.session_state["hc_result"] = {"at": time.strftime("%d %b %Y %H:%M"), "issues": issues, "pbx": pick}
        res = st.session_state.get("hc_result")
        if not res:
            return
        iss = res["issues"]
        red = sum(1 for x in iss if x["_s"] == "red")
        amb = sum(1 for x in iss if x["_s"] == "amber")
        k1, k2, k3, k4 = st.columns(4)
        for col, lab, val in ((k1, "Systems checked", len(res["pbx"])), (k2, "Fix now", red), (k3, "Check", amb),
                              (k4, "Info", sum(1 for x in iss if x["_s"] == "info"))):
            col.markdown(f'<div class="pe-kpi"><div class="l">{lab}</div><div class="v">{val}</div></div>', unsafe_allow_html=True)
        st.caption(f"Run at {res['at']}.")
        if not red and not amb:
            st.success("All clear – no separation problems found on the systems checked.")
        summary = []
        for pid in res["pbx"]:
            nm = ps.get(pid, {}).get("name", pid)
            mine = [x for x in iss if x["Phone system"] == nm]
            summary.append({"Phone system": nm, "🔴 Fix now": sum(1 for x in mine if x["_s"] == "red"),
                            "🟠 Check": sum(1 for x in mine if x["_s"] == "amber"), "🔵 Info": sum(1 for x in mine if x["_s"] == "info"),
                            "Result": "✅ Clear" if not any(x["_s"] in ("red", "amber") for x in mine) else "⚠ Issues"})
        show_df(pd.DataFrame(summary))
        if iss:
            order = {"red": 0, "amber": 1, "info": 2}
            full = pd.DataFrame(sorted(iss, key=lambda x: (order[x["_s"]], x["Phone system"], x["Area"])))
            df = full[[c for c in full.columns if not str(c).startswith("_")]]
            show_df(df, height=min(700, 38 + 35 * len(df)))
            st.download_button("Download as CSV (for the audit record)", df.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"health-check-{time.strftime('%Y-%m-%d')}.csv", mime="text/csv")
            health_fixes(ps, ts, iss)


def admin_view():
    hero_slot = st.empty()
    ts, ps = tenants(), pbxs()
    stor = get_store()
    data, store_err = store_data()
    owner = bool(st.session_state.get("owner"))
    who = st.session_state.get("who", "admin")
    who_am = who
    status = {pid: pbx_status(pid) for pid in ps}
    any_online = any(v[0] for v in status.values())

    with st.sidebar:
        sidebar_brand()
        rows = "".join(f'<div class="pe-status" title="{esc(status[pid][2])}">{esc(ps[pid].get("name", pid))}<b><span class="d{"" if status[pid][0] else " off"}"></span>'
                       f'{"Online" if status[pid][0] else ("Paused" if "Paused" in status[pid][2] else "Offline")}</b></div>' for pid in ps) or '<div class="pe-status">Phone systems<b>none yet</b></div>'
        store_row = (f'<div class="pe-status">Data store<b><span class="d{" off" if store_err else ""}"></span>{"Error" if store_err else "Connected"}</b></div>'
                     if stor else '<div class="pe-status">Data store<b><span class="d off"></span>Not set up</b></div>')
        render_html(rows + store_row + f'<div class="pe-status">Signed in as<b>{esc(who)}</b></div>')
        st.write("")
        n_contacts = sum(status.get(tenant_pbx(s), (0, {}, ""))[1].get(dn_for(t.get("phonebook", s)), 0) for s, t in ts.items())
        tiles = "".join(f'<div class="pe-kpi"><div class="l">{label}</div><div class="v">{val}</div></div>' for label, val in (
            ("Customers", len(ts)), ("Phone systems", len(ps)), ("Contacts", n_contacts)))
        render_html(f'<div style="display:grid;gap:10px">{tiles}</div>')
        st.write("")
        if st.button("↻ Refresh", **FULL_WIDTH):
            _bump_status()
            _load_store.clear()
            st.rerun()
        if st.button("Log out", **FULL_WIDTH):
            st.session_state.clear()
            st.rerun()

    if store_err:
        st.error(f"Data store problem: {store_err}")
    elif not stor:
        st.warning("No data store yet, so new phone systems and customers have to be pasted into Secrets. "
                   "See **How to → One-time setup** to switch it on.")

    for pid in ps:
        if ps[pid].get("show_ldap_password") and sum(1 for s_ in ts if tenant_pbx(s_) == pid) > 1:
            st.error(f"**{ps[pid].get('name', pid)}:** *Show LDAP password to customers* is on, but this PBX has more than one customer. "
                     "Turn it off (Phone systems → Settings) – the master LDAP login must never go to customers on a shared PBX.")
        if status[pid][0] and not ps[pid].get("skip_root_check"):
            allowed = {str(x) for x in (ps[pid].get("root_ok") or [])}
            rx = [u for u in root_extensions(pid) if u["extension"] not in allowed]
            if rx:
                st.warning(f"**{ps[pid].get('name', pid)}:** {len(rx)} extension(s) sit in the top-level department, so on Wave they can "
                           f"see **every customer** on this PBX: "
                           + ", ".join(f"{u['extension']} {u['name']}".strip() for u in sorted(rx, key=lambda x: x["extension"])[:15])
                           + (" …" if len(rx) > 15 else "")
                           + ". Move each into its customer's department (Customers → Wave contacts → Extensions…, or on the PBX: "
                             "Contacts → Contact Management → Change Department), then press ↻ Refresh. "
                             "If they're your own staff or services and are meant to see everyone, mark them as yours.")
                if stor and ps[pid]["_src"] == "store":
                    with st.expander(f"Mark some of these as ours on {ps[pid].get('name', pid)}"):
                        keep = st.multiselect("Allowed to see every customer", [u["extension"] for u in rx],
                                              format_func=lambda e, rx=rx: next((f"{u['extension']} {u['name']}".strip() for u in rx if u["extension"] == e), e),
                                              key=f"rootok::{pid}")
                        if st.button("These are ours – stop flagging them", key=f"rootokb::{pid}", disabled=not keep):
                            save(lambda d, pid=pid, keep=keep: d["pbx"][pid].update(
                                root_ok=sorted(set(d["pbx"][pid].get("root_ok") or []) | set(keep))), f"Allow top-level extensions on {pid}")
                            st.rerun()

    names = ["Customers", "Health check", "Add customer", "Departments", "Wave & contacts", "Desk phones", "Phone systems"] + (["Staff"] if owner else []) + ["How to"]
    tabs = dict(zip(names, st.tabs(names)))

    # ---------------------------------------------------- customers
    with tabs["Customers"]:
        with st.container(key="card-tenants"):
            section_header("01", "Customers", "Everyone who can log in and manage a phone book")
            if not ts:
                empty_state(ICON_USERS, "No customers yet", [
                    "Add your phone systems on the Phone systems tab",
                    "Open Add customer, pick their phone system and enter the company name",
                    "Send the customer the login details it gives you",
                ])
            else:
                rows = []
                for slug, t in ts.items():
                    pid = tenant_pbx(slug)
                    dn = dn_for(t.get("phonebook", slug))
                    online, counts, _ = status.get(pid, (False, {}, ""))
                    wo = bool(t.get("wave_only"))
                    rows.append({"Customer": t.get("name", slug), "Login": slug, "Brand": brand_of(slug)["name"],
                                 "Phone system": ps.get(pid, {}).get("name", pid or "—"),
                                 "Wave contacts": t.get("wave_dept_name") or "—",
                                 "Desk phones": "✅ Download" if t.get("xml_on") else ("⚠ Old LDAP – convert" if not wo else "Off"),
                                 "Login status": "No login yet" if t.get("admin_managed") else ("Disabled" if t.get("disabled") else "Active")})
                f1, f2, f3 = columns([3, 1.4, 1.4])
                with f1:
                    cq = st.text_input("Find a customer", key="cust_q", placeholder="Type part of a name, login or department").strip().lower()
                with f2:
                    fp = st.selectbox("Phone system", ["all"] + list(ps), key="cust_fp",
                                      format_func=lambda k: "All systems" if k == "all" else ps[k].get("name", k))
                with f3:
                    fm = st.selectbox("Show", ["all", "dl", "book", "nologin"], key="cust_fm",
                                      format_func=lambda k: {"all": "Everyone", "dl": "Desk-phone downloads on", "book": "Old LDAP – to convert",
                                                             "nologin": "No login yet"}[k])
                def _keep(r):
                    t_ = ts[r["Login"]]
                    if cq and cq not in " ".join(str(v) for v in r.values()).lower():
                        return False
                    if fp != "all" and tenant_pbx(r["Login"]) != fp:
                        return False
                    if fm == "dl" and not t_.get("xml_on"):
                        return False
                    if fm == "book" and t_.get("wave_only"):
                        return False
                    if fm == "nologin" and not (t_.get("admin_managed") or not t_.get("password_hash")):
                        return False
                    return True
                frows = sorted([r for r in rows if _keep(r)], key=lambda r: str(r["Customer"]).lower())
                st.caption(f"{len(frows)} of {len(rows)} customers · click a row to manage it")
                pick = None
                if frows:
                    ev = st.dataframe(pd.DataFrame(frows), hide_index=True, on_select="rerun", selection_mode="single-row",
                                      key=f"cust_tbl::{cq}::{fp}::{fm}", height=min(460, 38 + 35 * len(frows)), **_stretch())
                    if ev and ev.selection.rows:
                        st.session_state["cust_sel"] = frows[ev.selection.rows[0]]["Login"]
                    logins = [r["Login"] for r in frows]
                    pick = st.session_state.get("cust_sel") if st.session_state.get("cust_sel") in logins else (
                        logins[0] if len(logins) == 1 else None)
                else:
                    st.info("No customers match – clear the search or filters.")
                if pick:
                    a, b = columns([2, 1])
                    with a:
                        render_html(f'<div class="pe-section"><div class="badge">→</div><div><div class="t">{esc(ts[pick].get("name", pick))}</div>'
                                    f'<div class="s">{esc(pick)} · {esc(pbx_label(tenant_pbx(pick)))}</div></div></div>')
                    with b:
                        if st.button("Open their phone book", type="primary", **FULL_WIDTH):
                            st.session_state["admin_as"] = pick
                            st.rerun()
                    t = ts[pick]
                    if t["_src"] == "store":
                        c1, c2, c3 = st.columns(3)
                        with c1:
                            if st.button("Reset password", **FULL_WIDTH):
                                pw = generate_password()
                                def _rp(d, pick=pick, pw=pw):
                                    rec = d["tenants"][pick]
                                    rec["password_hash"] = hash_password(pw)
                                    if rec.pop("admin_managed", None):
                                        rec["disabled"] = False
                                save(_rp, f"Reset password for {pick}")
                                bb = brand_of(pick)
                                st.session_state["once_login"] = {"title": f"New password for {t.get('name', pick)}", "login": pick, "pw": pw,
                                                                  "brand_name": bb["name"], "link": login_link(bb["key"])}
                                st.rerun()
                        with c2:
                            dis = bool(t.get("disabled"))
                            if st.button("Enable login" if dis else "Disable login", **FULL_WIDTH):
                                save(lambda d: d["tenants"][pick].update(disabled=not dis), f"{'Enable' if dis else 'Disable'} {pick}")
                                st.rerun()
                        with c3:
                            sure = st.checkbox("Confirm remove", key=f"rm::{pick}")
                            if st.button("Remove login", disabled=not sure, **FULL_WIDTH):
                                save(lambda d: d["tenants"].pop(pick, None), f"Remove customer {pick}")
                                st.rerun()
                        st.caption("Removing a login never deletes their phone book on the PBX.")
                        bs = brands()
                        cb1, cb2 = columns([2, 1])
                        with cb1:
                            cur = brand_of(pick)["key"]
                            nb = st.selectbox("Brand this customer sees", list(bs), index=list(bs).index(cur),
                                              format_func=lambda k: bs[k]["name"], key=f"brand::{pick}")
                        with cb2:
                            if st.button("Change brand", disabled=nb == cur, **FULL_WIDTH):
                                save(lambda d: d["tenants"][pick].update(brand=nb), f"Brand {pick} as {nb}")
                                st.rerun()
                        st.caption(f"Their login link: {login_link(brand_of(pick)['key'])}")
                        if not t.get("wave_only"):
                            with st.container(border=True):
                                st.markdown("**⚠ Still on an old LDAP phone book** – convert to Wave contacts + desk-phone download "
                                            "(safer: no master LDAP password on their phones).")
                                st.caption("Copies their phone book into their Wave contacts, turns on desk-phone downloads and gives you "
                                           "the new phone settings. Their old phone book stays on the PBX until you remove it, so phones "
                                           "keep working until you change them.")
                                if st.button("Convert to Wave + desk-phone downloads", type="primary", key=f"conv::{pick}"):
                                    try:
                                        with st.spinner("Converting…"):
                                            msg = convert_to_downloads(pick)
                                        st.session_state["conv_msg"] = (f"{t.get('name', pick)}: {msg}. Next: Desk phones tab for the new phone settings.", True)
                                    except Exception as e:
                                        st.session_state["conv_msg"] = (f"Couldn't convert: {e}", False)
                                    st.rerun()
                        if st.session_state.get("conv_msg"):
                            m_, ok_ = st.session_state.pop("conv_msg")
                            (st.success if ok_ else st.error)(m_)
                        wave_panel(pick, t)
                    else:
                        st.caption("This customer is set in Secrets, so it's read-only here – use *Phone systems → Move everything from Secrets* to manage it in the app.")
                _once("once_login", _login_card)
            for pid in ps:
                mine = {dn_for(t.get("phonebook", s)).lower() for s, t in ts.items() if tenant_pbx(s) == pid}
                orphans = [d for d in status[pid][1] if d not in PROTECTED_DNS and d.lower() not in mine]
                if orphans:
                    st.caption(f"{ps[pid].get('name', pid)}: phone books with no customer login yet – "
                               + ", ".join(f"{d.split(',')[0][3:]} ({status[pid][1][d]})" for d in orphans)
                               + ". Use Add customer with that name to give them a login.")

        with st.container(key="card-brands"):
            section_header("B", "Brands", "The name and support contacts each customer sees")
            bs = brands()
            bdf = pd.DataFrame([{"Key": k, "Name": v.get("name", ""), "Support email": v.get("email", ""),
                                 "Support phone": v.get("phone", "")} for k, v in bs.items()])
            if stor:
                edited_b = st.data_editor(bdf, hide_index=True, disabled=["Key"], key="brand_editor", **FULL_WIDTH)
                st.caption("Edit names / contacts here. New brands: ask for the key to be added (it's part of the login link).")
                if st.button("Save brands"):
                    newb = {r["Key"]: {"name": r["Name"], "email": r["Support email"], "phone": r["Support phone"]}
                            for _, r in edited_b.iterrows() if r["Key"]}
                    save(lambda d: d.__setitem__("brands", newb), "Update brands")
                    st.rerun()
            else:
                show_df(bdf)

    # ---------------------------------------------------- add customer
    with tabs["Add customer"]:
        with st.container(key="card-new"):
            section_header("02", "Add a customer", "Creates their department on the PBX and gives them a login")
            if not ps:
                st.info("Add a phone system first on the Phone systems tab.")
            else:
                bs = brands()
                b1, b2 = st.columns(2)
                with b1:
                    pid = st.selectbox("Phone system", list(ps), format_func=pbx_label, key="new_pbx")
                with b2:
                    new_brand = st.selectbox("Brand", list(bs), format_func=lambda k: bs[k]["name"], key="new_brand",
                                             help="What the customer sees: name, support email and phone")
                name = st.text_input("Company name", placeholder="e.g. Rehal Autohaus Ltd", key=f"new_name::{st.session_state.get('new_gen', 0)}")
                method = "dept" if stor else "book"
                if not stor:
                    st.warning("Needs the data store.")
                if method == "dept":
                    two = st.toggle("Company department with a sub-department (engineering standard)", value=True, key="new_two",
                                    help="e.g. Rehal_Autohaus → Rehal. Extensions and contacts go in the sub-department.")
                    base_nm = wv.dept_name_for(name) if name else ""
                    d1, d2 = st.columns(2)
                    with d1:
                        par_nm = st.text_input("Company department", value=base_nm, key=f"new_par::{base_nm}",
                                               disabled=not two) if two else ""
                    with d2:
                        sub_nm = st.text_input("Sub-department (used in the phones' filter)" if two else "Department",
                                               value=(base_nm.split("_")[0] if two else base_nm), key=f"new_sub::{base_nm}::{two}").strip()
                    ext_text = st.text_input("Their extensions (optional)", placeholder="e.g. 1015-1018",
                                             help="Moved into their (sub-)department")
                    pdepts = dept_list(pid) if status[pid][0] else []
                    clash = next((d for d in pdepts if sub_nm and d["name"].lower() == sub_nm.lower()), None)
                    clash_owner = next((s_ for s_, t_ in ts.items() if clash and tenant_pbx(s_) == pid
                                        and str(t_.get("wave_dept_id")) == str(clash["id"])), None)
                    if clash_owner:
                        st.error(f"Department {clash['name']} already belongs to {ts[clash_owner].get('name', clash_owner)} – pick another name.")
                    elif clash:
                        st.info(f"Department {clash['name']} already exists on this PBX – it'll be linked, nothing is deleted.")
                    if sub_nm and not re.fullmatch(r"[A-Za-z0-9_&\- ]{2,40}", sub_nm):
                        st.warning("Keep department names to letters, numbers, spaces, _ - & (2–40 characters).")
                else:
                    mk_wave = st.toggle("Also set up Wave contacts (department)", value=False, disabled=not stor)
                    ext_text = st.text_input("Their extensions (optional)", placeholder="e.g. 2000-2005, 2010", disabled=not mk_wave) if stor else ""
                c1, c2 = st.columns(2)
                with c1:
                    login = st.text_input("Login", value=slugify(name) if name else "",
                                          help="Lowercase letters and numbers only." + (" Also the phone book: ou=<this>,dc=pbx,dc=com. "
                                               "Use an existing phone book's name (e.g. caleral) to link it." if method == "book" else "")).strip().lower()
                with c2:
                    st.text_input("Phone book", value=(f"Department {sub_nm}" if method == "dept" else (dn_for(login) if login else "")), disabled=True)
                valid = bool(re.fullmatch(r"[a-z0-9]{2,24}", login or "")) and login not in ("admin", "pbx") and login not in staff()
                if login and not valid:
                    st.warning("Use 2–24 lowercase letters/numbers (not 'admin', 'pbx' or a staff username).")
                match = next((d for d in status[pid][1] if method == "book" and login and d.lower() == dn_for(login).lower()), None)
                book = match.split(",")[0][3:] if match else login
                if match:
                    st.info(f"That phone book already exists on this PBX as {match} ({status[pid][1][match]} contacts) – it'll be linked, nothing is deleted.")
                if login in ts:
                    st.warning("That login already exists – choose another name, or use Customers → Reset password.")
                blocked = method == "dept" and (not sub_nm or bool(clash_owner) or (two and not par_nm)
                                                or not re.fullmatch(r"[A-Za-z0-9_&\- ]{2,40}", sub_nm or ""))
                if st.button("Create customer", type="primary",
                             disabled=not (name and valid) or not status[pid][0] or login in ts or blocked):
                    try:
                        pw = generate_password()
                        cl = get_client(pid)
                        info = {"login": login, "pw": pw, "brand_name": bs[new_brand]["name"], "link": login_link(new_brand)}
                        rec = {"name": name.strip(), "pbx": pid, "brand": new_brand, "password_hash": hash_password(pw),
                               "created": time.strftime("%Y-%m-%d"), "created_by": who}
                        if method == "dept":
                            depts_now = cl.list_departments()
                            by_nm = {d["name"].lower(): d for d in depts_now}
                            made = []
                            father = 1
                            if two:
                                par = by_nm.get(par_nm.lower())
                                father = par["id"] if par else cl.add_department(par_nm, 3, 1)
                                made += [] if par else [par_nm]
                            leaf = by_nm.get(sub_nm.lower())
                            leaf_id = leaf["id"] if leaf else cl.add_department(sub_nm, 3, father)
                            made += [] if leaf else [sub_nm]
                            wanted = wv.parse_extensions(ext_text or "")
                            moved = [u["user_id"] for u in cl.list_extension_users() if u["extension"] in wanted]
                            if moved:
                                cl.move_users_to_department(moved, leaf_id)
                            _apply_if(pid, cl)
                            rec.update(wave_only=True, wave_dept_id=leaf_id, wave_dept_name=sub_nm if not leaf else leaf["name"],
                                       **({"wave_parent_name": par_nm} if two else {}))
                            info["title"] = (f"{name} is ready – department {(par_nm + ' → ') if two else ''}{rec['wave_dept_name']}"
                                             + (f" (created: {', '.join(made)})" if made else " (existing)")
                                             + (f", {len(moved)} extension(s) moved." if moved else "."))
                        else:
                            created = cl.ensure_phonebook(book)
                            rec["phonebook"] = book
                            info["title"] = ("Phone book created on the PBX" if created else "Existing phone book linked") + f" – {name} is ready."
                            if stor and mk_wave:
                                want_name = wv.dept_name_for(name)
                                existing = next((d for d in cl.list_departments() if d["id"] != 1
                                                 and re.sub(r"[^a-z0-9]", "", d["name"].lower()) == re.sub(r"[^a-z0-9]", "", want_name.lower())), None)
                                dept_id = existing["id"] if existing else cl.add_department(want_name)
                                rec.update(wave_dept_id=dept_id, wave_dept_name=existing["name"] if existing else want_name)
                                pv = wv.merge_preview(cl.list_contacts(dn_for(book)), cl.list_external(dept_id))
                                for c in pv["to_book"]:
                                    try:
                                        cl.add_contact(dn_for(book), c)
                                    except Exception:
                                        pass
                                wv.sync(cl, dept_id, cl.list_contacts(dn_for(book)))
                                wanted = wv.parse_extensions(ext_text or "")
                                if wanted:
                                    cl.move_users_to_department([u["user_id"] for u in cl.list_extension_users() if u["extension"] in wanted], dept_id)
                                _apply_if(pid, cl)
                                info["title"] += f" Wave department: {rec['wave_dept_name']}" + (" (existing)" if existing else " (new)") + "."
                        if stor:
                            save(lambda d: d["tenants"].update({login: rec}), f"Add customer {login}")
                            if method == "dept" and phone_files_url():
                                try:
                                    set_phone_login(login, True)
                                    write_phone_file(login)
                                    info["title"] += " Desk-phone downloads are on (settings on the Desk phones tab)."
                                except Exception as e:
                                    info["title"] += f" (Desk-phone downloads couldn't be turned on yet: {e})"
                        else:
                            info["snippet"] = (f'[tenants.{login}]\nname = {toml_str(rec["name"])}\npbx = "{pid}"\nbrand = "{new_brand}"\n'
                                               f'phonebook = "{book}"\npassword_hash = "{rec["password_hash"]}"')
                        st.session_state["once_new"] = info
                        st.session_state["new_gen"] = st.session_state.get("new_gen", 0) + 1
                        st.session_state["dept_gen"] = st.session_state.get("dept_gen", 0) + 1
                        _bump_status()
                        st.rerun()
                    except Exception as e:
                        st.error(f"Couldn't create the customer: {e}")
                _once("once_new", _login_card)

    # ---------------------------------------------------- departments
    with tabs["Departments"]:
        with st.container(key="card-depts"):
            section_header("D", "Departments", "Every customer department on a PBX – check Wave visibility and bring them into the app")
            online_ps = [p for p in ps if status[p][0]]
            if not online_ps:
                st.caption("No phone systems online.")
            else:
                dpid = st.selectbox("Phone system", online_ps, format_func=pbx_label, key="dept_pbx")
                dclient = get_client(dpid)
                ck = f"deptcache::{dpid}"
                if st.button("↻ Re-read from the PBX", key="dept_reload") or ck not in st.session_state:
                    try:
                        st.session_state[ck] = {"depts": dclient.list_departments(), "users": dclient.list_extension_users(),
                                                "ext": dclient.list_external()}
                    except Exception as e:
                        st.error(f"Couldn't read departments: {e}")
                        st.session_state.pop(ck, None)
                dc = st.session_state.get(ck)
                if dc:
                    norm = lambda x: re.sub(r"[^a-z0-9]", "", str(x).lower())
                    mine = {s_: t_ for s_, t_ in ts.items() if tenant_pbx(s_) == dpid}
                    by_dept = {int(t_["wave_dept_id"]): s_ for s_, t_ in mine.items() if t_.get("wave_dept_id")}
                    by_book = {norm(t_.get("phonebook", s_)): s_ for s_, t_ in mine.items()}
                    books = {norm(d_.split(",")[0][3:]): d_.split(",")[0][3:] for d_ in status[dpid][1] if d_ not in PROTECTED_DNS}
                    rows, unlinked = [], []
                    dm = {d_["id"]: d_ for d_ in dc["depts"]}
                    kids = {}
                    for d_ in dc["depts"]:
                        kids.setdefault(d_["father_id"], []).append(d_["id"])
                    def _sub(i):
                        out = [i]
                        for k_ in kids.get(i, []):
                            out += _sub(k_)
                        return out
                    def _owner(i):
                        """App customer linked to this department, one below it, or one above it."""
                        for j in _sub(i):
                            if j in by_dept:
                                return by_dept[j]
                        f_ = dm.get(i, {}).get("father_id")
                        while f_ and f_ != 1:
                            if f_ in by_dept:
                                return by_dept[f_]
                            f_ = dm.get(f_, {}).get("father_id")
                        return None
                    def _path(d_):
                        return (dm[d_["father_id"]]["name"] + " → " if d_["father_id"] not in (0, 1) and d_["father_id"] in dm else "") + d_["name"]
                    for d in sorted(dc["depts"], key=lambda x: (x["id"] != 1, _path(x).lower())):
                        n_ext = sum(1 for u in dc["users"] if u["department_id"] == d["id"])
                        off = [u["extension"] for u in dc["users"] if u["department_id"] == d["id"] and not u.get("in_contacts", True)]
                        n_w = sum(1 for w in dc["ext"] if int(w.get("department_id") or 0) == d["id"])
                        who = (_owner(d["id"]) or by_book.get(norm(d["name"]))) if d["id"] != 1 else None
                        if d["id"] == 1:
                            vis = "All contacts" if d["policy_id"] == 1 else "Department & Sub-Department (= everyone below)"
                            note = f"⚠ {n_ext} extension(s) here can see every customer" if n_ext else "✅ empty"
                        else:
                            vis = "✅ Own department only" if d["policy_id"] == 3 else ("⚠ All contacts" if d["policy_id"] == 1 else f"policy {d['policy_id']}")
                            note = "⚠ can see other customers" if d["policy_id"] != 3 else ("empty" if not (n_ext or n_w) else "")
                            if not who and not kids.get(d["id"]):
                                unlinked.append(d)   # leaf departments only – a company dept comes in via its sub-department
                        if off:
                            note = ((note + " · ") if note else "") + f"⚠ not synced to contacts: {', '.join(sorted(off))}"
                        rows.append({"Department": _path(d) if d["id"] != 1 else d["name"], "Extensions": n_ext, "Wave contacts": n_w, "Visibility": vis,
                                     "In the app": (ts[who].get("name", who) + (" (department)" if ts[who].get("wave_only") else " (old phone book)")) if who else "—",
                                     "Old phone book": books.get(norm(d["name"]), "—"), "Check": note})
                    show_df(pd.DataFrame(rows), height=min(620, 38 + 35 * len(rows)))
                    st.caption(f"{len(dc['depts']) - 1} customer departments · {len(unlinked)} not in the app yet.")
                    off_all = sorted(u["extension"] for u in dc["users"] if not u.get("in_contacts", True))
                    if off_all:
                        st.warning(f"**{len(off_all)} extension(s) aren't synced to contacts:** {', '.join(off_all)}. Wave can ignore "
                                   "their department and show them every customer's contacts. Fix: edit the extension on the PBX, "
                                   "switch on its sync-to-contacts option, give it a display name, save and Apply Changes – then clear "
                                   "Wave's data on the phone and log in again.")
                    if unlinked and stor:
                        st.markdown("**Bring departments into the app** – as department-method customers (a company department comes in "
                                    "through its sub-department). Nothing on the PBX changes. "
                                    "They're admin-managed (no login) until you press *Reset password* for them on the Customers tab.")
                        allsel = st.checkbox(f"All {len(unlinked)} not in the app yet", key="dept_all")
                        pick_ids = [d["id"] for d in unlinked] if allsel else st.multiselect(
                            "Departments", [d["id"] for d in unlinked],
                            format_func=lambda i: _path(next(d for d in unlinked if d["id"] == i)), key="dept_pick")
                        if st.button(f"Bring {len(pick_ids)} into the app", type="primary", disabled=not pick_ids):
                            taken = set(ts) | set(staff()) | {"admin", "pbx"}
                            new = {}
                            for i in pick_ids:
                                d = next(x for x in unlinked if x["id"] == i)
                                par_ = dm.get(d["father_id"]) if d["father_id"] not in (0, 1) else None
                                cname = (par_ or d)["name"]
                                base = slugify(cname) or f"dept{i}"
                                slug_ = base
                                n_ = 2
                                while slug_ in taken or slug_ in new:
                                    slug_, n_ = f"{base}{n_}", n_ + 1
                                new[slug_] = {"name": cname.replace("_", " ").strip(), "pbx": dpid, "brand": "sycomms",
                                              "wave_only": True, "wave_dept_id": d["id"], "wave_dept_name": d["name"],
                                              **({"wave_parent_name": par_["name"]} if par_ else {}),
                                              "admin_managed": True, "disabled": True,
                                              "created": time.strftime("%Y-%m-%d"), "created_by": who_am}
                            save(lambda dd: dd["tenants"].update(new), f"Bring {len(new)} departments into the app from {dpid}")
                            st.session_state["dept_msg"] = f"Added {len(new)} customer(s): " + ", ".join(v["name"] for v in new.values())
                            st.rerun()
                    if st.session_state.get("dept_msg"):
                        st.success(st.session_state.pop("dept_msg"))

    with tabs["Wave & contacts"]:
        wave_tab(ps, status, ts)

    with tabs["Health check"]:
        health_tab(ps, status, ts)

    # ---------------------------------------------------- phone settings
    with tabs["Desk phones"]:
        with st.container(key="card-phones"):
            section_header("03", "Desk phones", "Each customer's phones download their own phone book (their Wave contacts)")
            if not ts:
                st.caption("No customers yet.")
            else:
                pick_p = st.selectbox("Customer", sorted(ts, key=lambda k: ts[k].get("name", k).lower()),
                                      format_func=lambda k: f"{ts[k].get('name', k)} ({k})", key="phones_pick")
                st.caption(f"Phone system: {pbx_label(tenant_pbx(pick_p))}")
                if not ts[pick_p].get("wave_only"):
                    st.warning("This customer still uses an old LDAP phone book. Convert them on the Customers tab "
                               "(pick them → **Convert to Wave + desk-phone downloads**).")
                phone_download_panel(pick_p, key=f"dp::{pick_p}")
                if not ts[pick_p].get("wave_only"):
                    with st.expander("Old LDAP phone settings (until their phones are moved over)"):
                        phone_setup_panel(pick_p, admin=True, key=f"ps::{pick_p}")

    with tabs["Phone systems"]:
        with st.container(key="card-pbx"):
            section_header("04", "Phone systems", "The PBXs this app manages phone books on")
            if not ps:
                empty_state(ICON_BOOK, "No phone systems yet", ["Fill in Add a phone system below", "Press Test & save", "Then add customers"])
            for pid, p in ps.items():
                online, counts, err = status[pid]
                n_cust = sum(1 for s in ts if tenant_pbx(s) == pid)
                with st.expander(f"{'🟢' if online else '🔴'}  {p.get('name', pid)} — {urlparse(_url(p)).hostname}"
                                 f" · {n_cust} customer{'s' if n_cust != 1 else ''}{' · demo' if p.get('mock') else ''}", expanded=not online):
                    client = get_client(pid)
                    ep = getattr(client, "endpoint", None)
                    st.caption((f"Endpoint: {ep.mode.upper()} {ep.url}" if ep else "Not connected yet.")
                               + f" · Auto-apply {'on' if auto_apply(pid) else 'off'}"
                               + f" · Saved in {'the app' if p['_src'] == 'store' else 'Secrets'} · App version {VERSION}")
                    if err:
                        st.error(err)
                    c1, c2 = st.columns(2)
                    with c1:
                        if st.button("Test connection", type="primary", key=f"test::{pid}", disabled=client is None, **FULL_WIDTH):
                            try:
                                if hasattr(client, "auth"):
                                    client.cookie = None
                                try:
                                    client.login(force=True)
                                except TypeError:
                                    _make_client.clear()
                                    client = get_client(pid)
                                    client.login(force=True)
                                st.success(f"Logged in and found {len(client.phonebook_dns())} phone book(s).")
                                _bump_status()
                            except Exception as e:
                                st.error(str(e))
                            for line in getattr(client, "last_probe", []):
                                st.caption(line)
                    with c2:
                        if st.button("Apply changes on this PBX", key=f"apply::{pid}", disabled=not online, **FULL_WIDTH):
                            try:
                                client.apply_changes()
                                st.success("Apply Changes sent.")
                            except Exception as e:
                                st.error(str(e))
                    if counts:
                        who_has = {dn_for(t.get("phonebook", s)).lower(): t.get("name", s) for s, t in ts.items() if tenant_pbx(s) == pid}
                        show_df(pd.DataFrame([{"Phone book": d, "Contacts": n,
                                               "Customer": "Extensions (built-in, never edited)" if d in PROTECTED_DNS else who_has.get(d.lower(), "— no login yet")}
                                              for d, n in counts.items()]))
                    if p["_src"] == "store":
                        st.markdown("**Settings**")
                        with st.form(f"edit::{pid}"):
                            e1, e2 = st.columns(2)
                            with e1:
                                new_web = st.text_input("New web login password", type="password", help="Leave blank to keep the current one")
                                new_aa = st.toggle("Apply changes automatically after customers publish", value=bool(p.get("auto_apply", True)))
                                tls_opts = ["StartTLS", "LDAP", "LDAPS"]
                                new_tls = st.selectbox("Phones' LDAP encryption (department method)", tls_opts,
                                                       index=tls_opts.index(p.get("ldap_tls") or "StartTLS") if (p.get("ldap_tls") or "StartTLS") in tls_opts else 0,
                                                       help="StartTLS on port 389 is the tested standard. Customers on separate phone books (old method) keep plain LDAP, as their phones are set up today.")
                            with e2:
                                new_bind = st.text_input("New LDAP root password", type="password", help="Leave blank to keep the current one")
                                new_skip = st.toggle("Don't check for extensions in the top-level department",
                                                     value=bool(p.get("skip_root_check", False)),
                                                     help="Turn on for a PBX with a single customer (e.g. your own in-house system)")
                                new_show = st.toggle("Show LDAP password to customers", value=bool(p.get("show_ldap_password", False)),
                                                     help="Only for a PBX with a single customer (e.g. in-house) – never on a shared PBX. Never shown to department-method customers.")
                            if new_show:
                                st.warning("Customers on this PBX will see the master LDAP password. Only leave this on if it has one customer.")
                            ok_list = p.get("root_ok") or []
                            clear_ok = st.checkbox(f"Clear the 'ours' list ({', '.join(map(str, ok_list))})", value=False) if ok_list else False
                            if st.form_submit_button("Save settings"):
                                def _edit(d, pid=pid):
                                    rec = d["pbx"][pid]
                                    rec.update(auto_apply=new_aa, show_ldap_password=new_show, skip_root_check=new_skip, ldap_tls=new_tls)
                                    if clear_ok:
                                        rec["root_ok"] = []
                                    if new_web:
                                        rec["password"] = new_web
                                    if new_bind:
                                        rec["bind_password"] = new_bind
                                save(_edit, f"Update phone system {pid}")
                                _make_client.clear()
                                st.rerun()
                        if n_cust == 0:
                            sure = st.checkbox("Confirm remove this phone system", key=f"rmpbx::{pid}")
                            if st.button("Remove phone system", disabled=not sure, key=f"rmpbxb::{pid}"):
                                save(lambda d, pid=pid: d["pbx"].pop(pid, None), f"Remove phone system {pid}")
                                st.rerun()
                        else:
                            st.caption("Move or remove its customers before this phone system can be removed.")
                    else:
                        st.caption("Set in Secrets – read-only here. Use *Move everything from Secrets* below to manage it in the app.")

        with st.container(key="card-addpbx"):
            section_header("05", "Add a phone system", "Tests the login first, then saves it" if stor else "Generates the block to paste into Secrets")
            if st.session_state.get("pbx_saved"):
                msg, had_bind = st.session_state.pop("pbx_saved")
                st.success(msg)
                if not had_bind:
                    st.info("No LDAP root password saved – add it later under this phone system's Settings so it can show on Phone settings.")
            with st.form("addpbx"):
                c1, c2 = st.columns(2)
                with c1:
                    p_name = st.text_input("Name", placeholder="e.g. Hosted PBX 51")
                    p_ip = st.text_input("WAN IP or hostname", placeholder="e.g. 185.195.118.51")
                    p_user = st.text_input("PBX web login username", value="SYCOMMS")
                    p_pw = st.text_input("PBX web login password", type="password") if stor else ""
                with c2:
                    p_id = st.text_input("Short ID (optional)", placeholder="made from the name if blank")
                    p_ldap = st.text_input("Address phones use for LDAP (optional)", placeholder="blank = the WAN IP")
                    p_bind = st.text_input("LDAP root password", type="password",
                                           help="From the PBX: System Settings → LDAP Server → Root Password") if stor else ""
                    p_aa = st.toggle("Apply changes automatically after customers publish", value=True)
                go = st.form_submit_button("Test & save" if stor else "Generate Secrets block")
            if go:
                scheme = "http" if (p_ip or "").strip().lower().startswith("http://") else "https"
                host = re.sub(r"^https?://", "", (p_ip or "").strip()).split("/")[0]
                pid = (p_id or slugify(p_name or "")).strip().lower()
                if not (p_name and host and p_user and re.fullmatch(r"[a-z0-9]{2,24}", pid)):
                    st.error("Please fill in the name, WAN IP and username (ID: letters/numbers only).")
                elif pid in ps:
                    st.error(f"There's already a phone system with the ID '{pid}' – choose another.")
                elif stor and not p_pw:
                    st.error("Please enter the PBX web login password.")
                else:
                    rec = {"name": p_name.strip(), "url": f"{scheme}://{host}", "endpoint": f"{scheme}://{host}/ucm/cgi", "mode": "cgi",
                           "username": p_user.strip(), "ldap_server": (p_ldap or host.split(":")[0]).strip(), "ldap_port": 389,
                           "auto_apply": p_aa, "verify_tls": False, "show_ldap_password": False,
                           "added": time.strftime("%Y-%m-%d"), "added_by": who}
                    if stor:
                        # no fixed endpoint: tries /ucm/cgi (GCC) then /cgi (stand-alone UCM, e.g. port 8089)
                        test = UCMClient(base_url=rec["url"], username=rec["username"], password=p_pw,
                                         endpoint=None, mode="cgi", verify_tls=False)
                        try:
                            test.login(force=True)
                            rec["endpoint"] = test.endpoint.url
                            books = test.phonebook_counts()
                            rec.update(password=p_pw, bind_password=p_bind)
                            save(lambda d: d["pbx"].update({pid: rec}), f"Add phone system {pid} ({host})")
                            _bump_status()
                            st.session_state["pbx_saved"] = (f"Connected to {p_name} and saved. Found {len(books)} phone book(s): "
                                                             + ", ".join(d.split(',')[0][3:] for d in books), bool(p_bind))
                            st.rerun()
                        except Exception as e:
                            st.error(f"Not saved – couldn't log in: {e}")
                            st.caption("Check the username and password by signing in to the PBX web page. "
                                       "Don't keep retrying: repeated failures can lock the PBX login.")
                    else:
                        st.code("\n".join([
                            f"[pbx.{pid}]", f"name = {toml_str(rec['name'])}", f'url = "{rec["url"]}"', f'endpoint = "{rec["endpoint"]}"',
                            'mode = "cgi"', f"username = {toml_str(rec['username'])}", 'password = "PBX-WEB-LOGIN-PASSWORD"',
                            f'ldap_server = "{rec["ldap_server"]}"', "ldap_port = 389", 'bind_password = "LDAP-ROOT-PASSWORD"',
                            f"auto_apply = {'true' if p_aa else 'false'}", "verify_tls = false",
                        ]), language="toml")
                        st.caption("Paste at the end of Secrets, swap in the two passwords and save.")

        sec_p = {k: v for k, v in ps.items() if v["_src"] == "secrets"}
        sec_t = {k: v for k, v in ts.items() if v["_src"] == "secrets"}
        if stor and owner and not store_err and (sec_p or sec_t):
            with st.container(key="card-import"):
                section_header("06", "Move everything from Secrets", "Copies phone systems and customers into the data store")
                st.caption(f"Found in Secrets: {len(sec_p)} phone system(s), {len(sec_t)} customer(s). After copying, you can delete "
                           "their [pbx.…] and [tenants.…] blocks from Secrets – the app will keep working.")
                if st.button("Copy into the data store", type="primary"):
                    def _imp(d):
                        for k, v in sec_p.items():
                            if k not in d["pbx"]:
                                d["pbx"][k] = {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
                        for k, v in sec_t.items():
                            if k not in d["tenants"]:
                                d["tenants"][k] = {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
                    save(_imp, f"Import {len(sec_p)} phone systems and {len(sec_t)} customers from Secrets")
                    st.success("Copied. You can now remove those blocks from Secrets.")
                    st.rerun()

    # ---------------------------------------------------- staff (owner only)
    if "Staff" in tabs:
        with tabs["Staff"]:
            with st.container(key="card-staff"):
                section_header("07", "Staff logins", "Admin logins for your team – every change records who made it")
                if not stor:
                    st.info("Staff logins need the data store – see How to → One-time setup.")
                else:
                    sm = staff()
                    if sm:
                        show_df(pd.DataFrame([{"Name": v.get("name", k), "Username": k,
                                               "Status": "Disabled" if v.get("disabled") else "Active",
                                               "Added": v.get("added", "")} for k, v in sm.items()]))
                        a, b, c = st.columns([2, 1, 1])
                        with a:
                            sp = st.selectbox("Staff member", list(sm), key="staff_pick")
                        with b:
                            if st.button("Reset password", key="staff_reset", **FULL_WIDTH):
                                pw = generate_password()
                                save(lambda d: d["staff"][sp].update(password_hash=hash_password(pw)), f"Reset staff password {sp}")
                                st.session_state["once_staff"] = {"title": f"New password for {sp}", "login": sp, "pw": pw, "customer": False}
                                st.rerun()
                        with c:
                            dis = bool(sm[sp].get("disabled"))
                            if st.button("Enable" if dis else "Disable", key="staff_dis", **FULL_WIDTH):
                                save(lambda d: d["staff"][sp].update(disabled=not dis), f"{'Enable' if dis else 'Disable'} staff {sp}")
                                st.rerun()
                    with st.form("addstaff"):
                        c1, c2 = st.columns(2)
                        with c1:
                            s_name = st.text_input("Name", placeholder="e.g. Kelly")
                        with c2:
                            s_user = st.text_input("Username", placeholder="e.g. kelly")
                        add = st.form_submit_button("Add staff login")
                    if add:
                        u = (s_user or "").strip().lower()
                        if not (s_name and re.fullmatch(r"[a-z0-9._-]{2,24}", u)) or u == "admin" or u in ts or u in sm:
                            st.error("Enter a name and a new username (letters/numbers, not 'admin' or a customer login).")
                        else:
                            pw = generate_password()
                            save(lambda d: d["staff"].update({u: {"name": s_name.strip(), "password_hash": hash_password(pw),
                                                                   "added": time.strftime("%Y-%m-%d")}}), f"Add staff {u}")
                            st.session_state["once_staff"] = {"title": f"Login for {s_name}", "login": u, "pw": pw, "customer": False}
                            st.rerun()
                    _once("once_staff", _login_card)
                    st.caption("Staff can do everything except manage staff logins. The owner login (admin) stays in Secrets.")

    # ---------------------------------------------------- how to
    with tabs["How to"]:
        with st.container(key="card-howto"):
            section_header("08", "How to", "Step-by-step guides for the team")
            st.markdown(HOW_TO)
        with st.container(key="card-setup-store"):
            section_header("09", "One-time setup: data store", "So nobody has to edit Streamlit Secrets again")
            if stor and not store_err:
                st.success(f"Connected: {stor.label}")
            else:
                st.markdown("""
1. In GitHub create a new **private** repository, e.g. `phonebook-data` (tick *Add a README* so it isn't empty).
2. GitHub → your picture → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
   - *Repository access*: **Only select repositories** → `phonebook-data`.
   - *Permissions → Repository permissions*: **Contents → Read and write**. Nothing else.
   - Set an expiry you're happy with (put a reminder in your diary to renew it).
3. Press the button below to make an encryption key.
4. Add this to Streamlit Secrets once, then save and reboot the app:
""")
                if st.button("Make an encryption key"):
                    st.session_state["newkey"] = new_key()
                k = st.session_state.get("newkey", "PRESS-THE-BUTTON-ABOVE")
                st.code(f'[store]\ngithub_token = "github_pat_..."\nrepo = "sammyatt2010-hub/phonebook-data"\nkey = "{k}"', language="toml")
                st.caption("Keep a copy of the key somewhere safe (e.g. your password manager). If it's lost, saved PBX passwords "
                           "can't be read and would need entering again.")
                if store_err:
                    st.error(store_err)

    hero(hero_slot, f"{BRAND} · admin" + (" · demo mode" if any(is_mock(p) for p in ps) else ""), "Customer", "phone books",
         "Set up customers, hand out logins and get the right LDAP settings for their phones.", None, any_online or not ps)


# ============================================================ router
role = st.session_state.get("role")
if not role:
    if not cfg("app", "admin_password") and not tenants():
        st.error("This app isn't set up yet: add an [app] admin_password in Secrets.")
    else:
        login_screen()
elif role == "admin":
    if st.session_state.get("admin_as") in tenants():
        tenant_view(st.session_state["admin_as"], as_admin=True)
    else:
        admin_view()
else:
    tenant_view(st.session_state["tenant"])
