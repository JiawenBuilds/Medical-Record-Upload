"""SIS login manager: DPAPI round-trip where Windows can encrypt, Settings
fields, and the login / Nursing Mode flow against a made-up page. No real
credentials."""
import os, sys, json, time, types, tempfile, urllib.parse, importlib.util
SCRIPT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "app", "medical_records_uploader.py")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.stdout.reconfigure(encoding="utf-8")
spec = importlib.util.spec_from_file_location("u", SCRIPT)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
sys.excepthook = sys.__excepthook__
L = sys.modules["uploader.sis_login"]
U = m.MedicalRecordsUploader

ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name, flush=True)

# Made-up values only. Never a real SIS account.
FAKE_USER = "nurse.tester"
FAKE_PASS = "mock-pass-not-real"

# ── DPAPI round-trip (Windows only) ──
data = tempfile.mkdtemp(prefix="sislogin_")
if L.dpapi_available():
    L.save_sis_login(data, FAKE_USER, FAKE_PASS)
    blob = open(L.login_blob_path(data), "rb").read()
    check("ciphertext is not the username or password",
          FAKE_USER.encode() not in blob and FAKE_PASS.encode() not in blob)
    got = L.load_sis_login(data)
    check("DPAPI round-trip restores username and password", got == (FAKE_USER, FAKE_PASS))
    check("saved username can be read for Settings", L.saved_sis_username(data) == FAKE_USER)
    L.clear_sis_login(data)
    check("clearing removes the blob", not L.sis_login_saved(data))
else:
    check("DPAPI round-trip skipped: Windows DPAPI is not available on this computer", True)
    try:
        L.save_sis_login(data, FAKE_USER, FAKE_PASS)
        check("saving without DPAPI does not write a blob", not L.sis_login_saved(data))
    except OSError:
        check("saving without DPAPI refuses rather than storing plaintext",
              not os.path.exists(L.login_blob_path(data)))

# ── Settings: dots, save does not log or write the password ──
import tkinter as tk
root = tk.Tk(); root.withdraw()
app_data = tempfile.mkdtemp(prefix="sisgui_")
# Settings save path on the real uploader class, without opening the window.
u = U.__new__(U)
u._data_dir = app_data
u.logs = []; u.log = u.logs.append
u.sis_user_entry = tk.Entry(root); u.sis_pass_entry = tk.Entry(root, show="●")
check("password field shows dots", str(u.sis_pass_entry.cget("show")) in ("●", "•", "*"))
u.sis_user_entry.insert(0, FAKE_USER)
u.sis_pass_entry.insert(0, FAKE_PASS)
if L.dpapi_available():
    saved = u._save_sis_login_from_settings()
    blob = open(L.login_blob_path(app_data), "rb").read()
    joined = "\n".join(u.logs)
    check("save stores a blob and logs no secret",
          saved and L.sis_login_saved(app_data)
          and FAKE_PASS not in joined and FAKE_USER not in joined)
    check("password is not left in the Settings field as typed text",
          u.sis_pass_entry.get() != FAKE_PASS)
    cfg = os.path.join(app_data, "window_config.json")
    check("window_config.json was not written with the password",
          (not os.path.exists(cfg)) or FAKE_PASS not in open(cfg, encoding="utf-8").read())
    check("blob is not plaintext JSON", FAKE_PASS.encode() not in blob)
else:
    u._save_sis_login_from_settings()
    joined = "\n".join(u.logs)
    check("without DPAPI, save logs no secret", FAKE_PASS not in joined and FAKE_USER not in joined)
    check("without DPAPI, no plaintext login file",
          not os.path.exists(os.path.join(app_data, "sis_login.bin"))
          or FAKE_PASS.encode() not in open(os.path.join(app_data, "sis_login.bin"), "rb").read())
root.destroy()

# ── Login and Nursing Mode against the mock page ──
from selenium import webdriver
o = webdriver.ChromeOptions(); o.add_argument("--headless=new"); o.add_argument("--window-size=1200,900")
d = webdriver.Chrome(options=o)

def load(opts):
    url = "file:///" + os.path.join(HERE, "sis_login_mock.html").replace("\\", "/") + "#" + \
          urllib.parse.quote(json.dumps(opts))
    d.get("about:blank"); d.get(url)
    time.sleep(0.15)

def make(creds=True):
    u = U.__new__(U)
    u.driver = d
    u.logs = []; u.log = u.logs.append
    u._data_dir = tempfile.mkdtemp(prefix="sismock_")
    u.processing = True
    u._ui = lambda f, *a, **k: f(*a, **k)
    u._ui_wait = lambda f, *a, **k: True
    u._set_title_progress = lambda t: None
    if creds:
        u._sis_credentials_saved = lambda: True
        u._decrypt_sis_login = lambda: (FAKE_USER, FAKE_PASS)
    else:
        u._sis_credentials_saved = lambda: False
        u._decrypt_sis_login = lambda: None
    return u

def secrets_in_logs(u):
    text = "\n".join(u.logs)
    return FAKE_PASS in text or FAKE_USER in text

try:
    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "nursing_needed"})
    u = make()
    outcome = u._prepare_sis_session()
    ev = d.execute_script("return window.events")
    clicks = d.execute_script("return window.loginClicks")
    check("login form filled once and Nursing Mode switched",
          outcome == "ready" and clicks == 1 and "nursing" in ev
          and u._search_box_showing())
    check("login logs do not contain the username or password", not secrets_in_logs(u))

    load({"user": FAKE_USER, "pass": FAKE_PASS, "start": "signed_in"})
    u = make()
    outcome = u._prepare_sis_session()
    clicks = d.execute_script("return window.loginClicks")
    check("already signed in: credentials are not typed",
          outcome == "ready" and clicks == 0 and u._search_box_showing())

    load({"user": FAKE_USER, "pass": FAKE_PASS, "start": "signed_in_other"})
    u = make()
    outcome = u._prepare_sis_session()
    ev = d.execute_script("return window.events")
    clicks = d.execute_script("return window.loginClicks")
    check("already signed in, not Nursing: switch without retyping",
          outcome == "ready" and clicks == 0 and "nursing" in ev and u._search_box_showing())

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "reject"})
    u = make()
    outcome = u._prepare_sis_session()
    clicks = d.execute_script("return window.loginClicks")
    u._fill_and_login_once()
    clicks2 = d.execute_script("return window.loginClicks")
    check("rejected password is tried once, never retried",
          outcome == "need_person" and clicks == 1 and clicks2 == 1)
    check("rejected login logs contain no secret", not secrets_in_logs(u))

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "mfa"})
    u = make()
    outcome = u._prepare_sis_session()
    check("MFA after login falls back to the person",
          outcome == "need_person" and u._person_only_screen())

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "org"})
    u = make()
    outcome = u._prepare_sis_session()
    centers = d.execute_script("return window.centerClicks")
    check("center picker: do not guess a center, wait for the person",
          outcome == "need_person" and centers == [] and u._org_picker_showing())

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "change"})
    u = make()
    check("password change falls back to the person",
          u._prepare_sis_session() == "need_person")

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "lock"})
    u = make()
    check("lockout falls back to the person",
          u._prepare_sis_session() == "need_person")

    load({"start": "cloud"})
    u = make()
    outcome = u._prepare_sis_session()
    check("Cloud Identity Login is clicked; if the next page is still that button, wait",
          outcome == "need_person" and d.execute_script("return window.idpClicks") == 1
          and d.execute_script("return window.loginClicks") == 0)

    load({"user": FAKE_USER, "pass": FAKE_PASS, "start": "cloud", "cloudThen": "form",
          "after": "nursing_needed"})
    u = make()
    outcome = u._prepare_sis_session()
    check("first Login-only screen, then username and password, filled once",
          outcome == "ready" and d.execute_script("return window.idpClicks") == 1
          and d.execute_script("return window.loginClicks") == 1
          and u._search_box_showing())
    check("Login-only then form logs contain no secret", not secrets_in_logs(u))

    load({"user": FAKE_USER, "pass": FAKE_PASS, "start": "cloud", "cloudThen": "identifier",
          "after": "nursing_needed"})
    u = make()
    outcome = u._prepare_sis_session()
    check("first Login, then username page, then password page, submitted once",
          outcome == "ready" and d.execute_script("return window.idpClicks") == 1
          and d.execute_script("return window.loginClicks") == 1
          and u._search_box_showing())
    check("identifier login logs contain no secret", not secrets_in_logs(u))

    load({"user": FAKE_USER, "pass": FAKE_PASS, "start": "cloud", "cloudThen": "form",
          "after": "mfa"})
    u = make()
    outcome = u._prepare_sis_session()
    check("MFA after the Login-only path still waits for the person",
          outcome == "need_person" and d.execute_script("return window.idpClicks") == 1
          and d.execute_script("return window.loginClicks") == 1
          and u._person_only_screen())

    load({"user": FAKE_USER, "pass": FAKE_PASS, "start": "cloud", "cloudThen": "form",
          "after": "reject"})
    u = make()
    outcome = u._prepare_sis_session()
    clicks = d.execute_script("return window.loginClicks")
    u._fill_and_login_once()
    clicks2 = d.execute_script("return window.loginClicks")
    check("rejected password after the first Login is tried once, never retried",
          outcome == "need_person" and clicks == 1 and clicks2 == 1)

    load({"user": FAKE_USER, "pass": FAKE_PASS, "start": "cloud", "cloudThen": "form",
          "after": "nursing_needed"})
    u = make()
    check("timeout path clicks the first Login, then fills username and password",
          u._try_auto_sign_in() and d.execute_script("return window.idpClicks") == 1
          and d.execute_script("return window.loginClicks") == 1
          and u._search_box_showing())

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "nursing_needed", "hideAccount": True})
    u = make()
    outcome = u._prepare_sis_session()
    check("missing account control: ask the person to switch",
          any("Nursing Mode" in line for line in u.logs))

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "nursing_needed"})
    u = make()
    check("timeout path: auto sign-in then Nursing Mode",
          u._try_auto_sign_in() and u._search_box_showing())

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "org"})
    u = make()
    asked = []
    u._ui_wait = lambda *a, **k: asked.append(a) or False
    stopped = not u._wait_for_sign_in()
    check("timeout on a center picker uses the existing wait and does not pick",
          d.execute_script("return window.centerClicks") == [] and asked)

    load({"user": FAKE_USER, "pass": FAKE_PASS})
    u = make(creds=False)
    outcome = u._prepare_sis_session()
    clicks = d.execute_script("return window.loginClicks")
    check("no saved credentials: the form is left for the person",
          outcome == "need_person" and clicks == 0)

    # Live SIS paints the password box, then the username, then PrimeNG Login.
    # Open Browser must still fill once and click the real Login button.
    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "nursing_needed",
          "primeButton": True, "delayUserMs": 1800, "delayButtonMs": 1800})
    u = make()
    outcome = u._prepare_sis_session()
    clicks = d.execute_script("return window.loginClicks")
    check("first Open Browser login clicks Login after the delayed PrimeNG form",
          outcome == "ready" and clicks == 1 and u._search_box_showing())
    check("delayed login logs contain no secret", not secrets_in_logs(u))

    load({"user": FAKE_USER, "pass": FAKE_PASS, "after": "nursing_needed",
          "primeButton": True})
    u = make()
    check("timeout path clicks the PrimeNG Login button once",
          u._try_auto_sign_in() and d.execute_script("return window.loginClicks") == 1
          and u._search_box_showing())

    # Headed live Chrome: this module never adds --headless.
    src = open(os.path.join(os.path.dirname(SCRIPT), "uploader", "browser.py"), encoding="utf-8").read()
    check("live Chrome stays headed (no headless flag in browser open)",
          "--headless" not in src)
finally:
    d.quit()

print("\nALL PASS" if ok else "\nSOME FAILED")
sys.exit(0 if ok else 1)
