"""SIS username and password: Windows DPAPI storage, form fill, Nursing Mode.

The blob lives in app/data/sis_login.bin (gitignored). Username and password
are encrypted together with CryptProtectData for the current Windows user.
Plaintext exists only in memory, and only when Settings shows the username
or Selenium is about to fill the login form. Nothing here writes the
username or password to logs, settings files, or exception text."""
from .shared import *  # noqa: F401,F403

LOGIN_BLOB_NAME = "sis_login.bin"
_PASSWORD_DOTS = "••••••••"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01

# Public SIS Complete login form (ids / data-test-id from the login bundle).
_USER_SELS = (
    "#username",
    "[data-test-id='lc-username']",
    "input[name='userName']",
    "input[name='username']",
)
_PASS_SELS = (
    "#password",
    "[data-test-id='lc-password']",
    "input[name='password'][type='password']",
    "input[type='password']",
)
_LOGIN_BTN_SELS = (
    "#LoginButton",
    "[data-test-id='lc-login']",
    "button[type='submit']",
)
_IDP_SELS = (
    "[data-test-id='lc-loginwithidp']",
)


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_available():
    """True when this process can call Windows CryptProtectData."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.crypt32.CryptProtectData)
    except Exception:
        return False


def _blob_from_bytes(data):
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob._keep = buf
    return blob


def _bytes_from_blob(blob):
    if not blob.pbData or not blob.cbData:
        return b""
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)


def _dpapi(crypt_name, data):
    """CryptProtectData / CryptUnprotectData for the current Windows user."""
    if not dpapi_available():
        raise OSError("Windows DPAPI is not available")
    inn = _blob_from_bytes(data)
    out = _DATA_BLOB()
    ok = getattr(ctypes.windll.crypt32, crypt_name)(
        ctypes.byref(inn), None, None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise OSError(crypt_name + " failed")
    return _bytes_from_blob(out)


def dpapi_protect(plain):
    """Encrypt bytes with CryptProtectData, current Windows user. Raises OSError."""
    return _dpapi("CryptProtectData", plain)


def dpapi_unprotect(cipher):
    """Decrypt a CryptProtectData blob for the current Windows user. Raises OSError."""
    return _dpapi("CryptUnprotectData", cipher)


def login_blob_path(data_dir):
    return os.path.join(data_dir, LOGIN_BLOB_NAME)


def sis_login_saved(data_dir):
    path = login_blob_path(data_dir)
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def save_sis_login(data_dir, username, password):
    """Encrypt username and password and write only ciphertext. Never logs them."""
    payload = json.dumps({"u": username, "p": password}, ensure_ascii=False).encode("utf-8")
    cipher = dpapi_protect(payload)
    os.makedirs(data_dir, exist_ok=True)
    path = login_blob_path(data_dir)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(cipher)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_sis_login(data_dir):
    """(username, password) from the blob, or None. Caller must not log the result."""
    path = login_blob_path(data_dir)
    try:
        with open(path, "rb") as f:
            cipher = f.read()
    except OSError:
        return None
    if not cipher:
        return None
    try:
        data = json.loads(dpapi_unprotect(cipher).decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    user, password = data.get("u"), data.get("p")
    if not isinstance(user, str) or not isinstance(password, str):
        return None
    if not user or not password:
        return None
    return user, password


def saved_sis_username(data_dir):
    """Username for the Settings field, or '' . Password is discarded at once."""
    got = load_sis_login(data_dir)
    if not got:
        return ""
    user, password = got
    password = None
    del got
    return user


def clear_sis_login(data_dir):
    path = login_blob_path(data_dir)
    try:
        os.remove(path)
    except OSError:
        pass


def password_is_placeholder(text):
    t = (text or "").strip()
    return (not t) or set(t) <= set("•*")


class SisLoginMixin:
    """Fill the SIS login form and switch to Nursing Mode when that is safe."""

    def _sis_credentials_saved(self):
        return sis_login_saved(self._data_dir)

    def _decrypt_sis_login(self):
        """Credentials for filling the form. Tests may replace this. Never log."""
        return load_sis_login(self._data_dir)

    def _save_sis_login_from_settings(self, quiet=False):
        """Save username/password from Settings. Does not write them to the log."""
        user_entry = self.__dict__.get("sis_user_entry")
        pass_entry = self.__dict__.get("sis_pass_entry")
        if user_entry is None or pass_entry is None:
            return False
        username = (user_entry.get() or "").strip()
        typed = pass_entry.get() or ""
        keep_password = password_is_placeholder(typed)
        password = "" if keep_password else typed
        if not username and keep_password and not self._sis_credentials_saved():
            return False
        if keep_password and self._sis_credentials_saved():
            shown = (self.__dict__.get("_sis_username_shown") or "").strip()
            if not username or username == shown:
                return True
        if not dpapi_available():
            if username or not keep_password:
                if not quiet:
                    self.log("⚠ SIS sign-in can be saved only on Windows (this computer cannot encrypt it).")
            return False
        if keep_password:
            existing = self._decrypt_sis_login()
            if not existing:
                if username and not quiet:
                    self.log("Enter the SIS password, then save the sign-in.")
                return False
            old_user, password = existing
            if not username:
                username = old_user
            existing = None
        if not username or not password:
            if not quiet:
                self.log("Enter the SIS username and password, then save the sign-in.")
            return False
        try:
            save_sis_login(self._data_dir, username, password)
        except OSError:
            if not quiet:
                self.log("⚠ SIS sign-in could not be saved.")
            return False
        finally:
            password = None
            typed = None
        try:
            pass_entry.delete(0, tk.END)
            if self._sis_credentials_saved():
                pass_entry.insert(0, _PASSWORD_DOTS)
        except Exception:
            pass
        self._sis_username_shown = username
        if not quiet:
            self.log("SIS sign-in saved.")
        return True

    def _restore_sis_login_fields(self):
        """Show the saved username; password stays dots. Decrypt only for the username."""
        user_entry = self.__dict__.get("sis_user_entry")
        pass_entry = self.__dict__.get("sis_pass_entry")
        if user_entry is None:
            return
        try:
            user_entry.delete(0, tk.END)
            name = saved_sis_username(self._data_dir)
            self._sis_username_shown = name
            if name:
                user_entry.insert(0, name)
            if pass_entry is not None:
                pass_entry.delete(0, tk.END)
                if self._sis_credentials_saved():
                    pass_entry.insert(0, _PASSWORD_DOTS)
        except Exception:
            pass

    def _login_read(self, key, read):
        """Reuse one Selenium read for the rest of this login poll."""
        cache = self.__dict__.get("_login_poll_cache")
        if cache is None:
            return read()
        if key not in cache:
            cache[key] = read()
        return cache[key]

    def _with_login_poll_cache(self, check):
        self._login_poll_cache = {}
        try:
            return check()
        finally:
            self._login_poll_cache = None

    def _shown(self, selector):
        def read():
            try:
                return any(e.is_displayed() for e in
                           self.driver.find_elements(By.CSS_SELECTOR, selector))
            except Exception:
                return False
        return self._login_read(("shown", selector), read)

    def _first_displayed(self, selectors):
        def read():
            for sel in selectors:
                try:
                    for el in self.driver.find_elements(By.CSS_SELECTOR, sel):
                        try:
                            if el.is_displayed():
                                return el
                        except StaleElementReferenceException:
                            continue
                except Exception:
                    continue
            return None
        return self._login_read(("first", tuple(selectors)), read)

    def _page_text(self):
        def read():
            try:
                return (self.driver.find_element(By.TAG_NAME, "body").text or "")[:4000]
            except Exception:
                return ""
        return self._login_read("text", read)

    def _page_url(self):
        def read():
            try:
                return (self.driver.current_url or "").lower()
            except Exception:
                return ""
        return self._login_read("url", read)

    def _search_box_showing(self):
        return self._shown("input[role='searchbox']")

    def _login_form_showing(self):
        return bool(self._first_displayed(_USER_SELS) and self._first_displayed(_PASS_SELS)
                    and not self._search_box_showing())

    def _username_field_showing(self):
        return bool(self._first_displayed(_USER_SELS) and not self._search_box_showing())

    def _identifier_showing(self):
        """Username or email first, password on the next page. Auth0 does this
        after the SIS Cloud Identity Login button."""
        return (self._username_field_showing() and not self._first_displayed(_PASS_SELS)
                and not self._search_box_showing())

    def _password_step_showing(self):
        """Password page after the username was already entered. Not the SIS
        form that paints the password box before the username field."""
        if self._search_box_showing() or self._username_field_showing():
            return False
        if not self._password_boxes():
            return False
        url = self._page_url()
        text = self._page_text().lower()
        return bool(getattr(self, "_sis_identifier_continued", False)
                    or "/login/password" in url
                    or "enter your password" in text
                    or "enter the password" in text)

    def _idp_login_showing(self):
        """First SIS screen: only the Cloud Identity Login button, no fields."""
        if (self._search_box_showing() or self._login_form_showing()
                or self._username_field_showing() or self._password_boxes()):
            return False
        return self._find_idp_login_button() is not None

    def _credential_screen_showing(self):
        return (self._login_form_showing() or self._identifier_showing()
                or self._password_step_showing())

    def _signed_out(self):
        """Sign-in page: password, Auth0 username, or the first SIS Login button."""
        try:
            shown = lambda sel: any(e.is_displayed() for e in
                                    self.driver.find_elements(By.CSS_SELECTOR, sel))
            if shown("input[type='password']") and not shown("input[role='searchbox']"):
                return True
        except Exception:
            pass
        return self._idp_login_showing() or self._identifier_showing()

    def _password_boxes(self):
        def read():
            try:
                return [e for e in self.driver.find_elements(By.CSS_SELECTOR, "input[type='password']")
                        if e.is_displayed()]
            except Exception:
                return []
        return self._login_read("password_boxes", read)

    def _person_only_screen(self):
        """MFA, organization pick, password change, lockout, or a login error.
        The first SIS Login button and the username/password pages are not
        person-only: those can be clicked or filled."""
        text = self._page_text().lower()
        url = self._page_url()
        if self._search_box_showing():
            return False
        if any(s in url for s in ("/u/mfa", "/mfa", "/mf")):
            return True
        credential = self._credential_screen_showing() or self._idp_login_showing()
        if (not credential and any(s in url for s in (
                "auth0.com", "loginwithredirect", "accounts.google", "okta.com"))):
            return True
        markers = (
            "verification code", "authenticator", "two-factor", "two factor",
            "multi-factor", "multifactor", "one-time code", "enter the code",
            "approve the sign", "check your phone",
            "select a center", "select center", "select an organization",
            "choose a center", "choose organization", "selectingorganization",
            "select your organization", "pick a center", "select organization",
            "please enter a new password", "password expired", "password has expired",
            "change your password", "reset your password",
            "account locked", "account is locked", "account inactive",
            "account is inactive", "incorrect username or password",
            "wrong username or password", "wrong email or password",
            "wrong password", "attempt remaining", "too many attempts",
        )
        if any(m in text for m in markers):
            return True
        if len(self._password_boxes()) >= 2:
            return True
        if self._org_picker_showing():
            return True
        return False

    def _org_picker_showing(self):
        """True when SIS is asking which center to open. Never used to pick one."""
        if self._search_box_showing() or self._login_form_showing():
            return False
        text = self._page_text().lower()
        if any(m in text for m in (
                "select a center", "select center", "select an organization",
                "choose a center", "choose organization", "selectingorganization",
                "select your organization", "pick a center", "select organization",
                "choose a facility", "select a facility")):
            return True
        try:
            centers = [e for e in self.driver.find_elements(
                By.CSS_SELECTOR, "[data-test-id='center-choice'], [data-center], .center-choice")
                       if e.is_displayed()]
            return len(centers) >= 2
        except Exception:
            return False

    def _login_rejected(self):
        text = self._page_text().lower()
        return any(m in text for m in (
            "incorrect username or password", "wrong username or password",
            "wrong email or password", "wrong password", "attempt remaining",
            "account locked", "account is locked", "too many attempts",
            "invalid username", "invalid password"))

    def _wait_login_or_session(self, timeout=12):
        """Wait until the login form, a person-only screen, or the search box shows.
        A password box alone is not enough: SIS can paint that before the username
        and Login controls."""
        try:
            self.driver.find_elements(By.CSS_SELECTOR, "body")
        except Exception:
            return
        end = time.time() + timeout
        while time.time() < end:
            def ready():
                if (self._search_box_showing() or self._login_form_showing()
                        or self._identifier_showing() or self._password_step_showing()
                        or self._person_only_screen() or self._left_login_form()):
                    return True
                # Before the click, the first Login button is enough to stop waiting.
                # After the click, keep waiting for the next page.
                return (self._idp_login_showing()
                        and not getattr(self, "_sis_idp_clicked", False))
            if self._with_login_poll_cache(ready):
                return
            time.sleep(0.15)

    def _native_login_button(self, host):
        """The clickable Login control. Live SIS puts id LoginButton on a PrimeNG
        host; the inner button is what actually submits."""
        if host is None:
            return None
        try:
            tag = (host.tag_name or "").lower()
        except StaleElementReferenceException:
            return None
        except Exception:
            tag = ""
        if tag == "button":
            return host
        try:
            for inner in host.find_elements(By.CSS_SELECTOR, "button"):
                try:
                    if inner.is_displayed():
                        return inner
                except StaleElementReferenceException:
                    continue
        except Exception:
            pass
        return host

    def _find_login_button(self):
        """Displayed Login button, or None. Never the Cloud Identity control."""
        host = self._first_displayed(_LOGIN_BTN_SELS)
        btn = self._native_login_button(host)
        if btn is not None:
            return btn
        try:
            for el in self.driver.find_elements(By.XPATH, "//button[normalize-space()='Login']"):
                try:
                    if not el.is_displayed():
                        continue
                    # Cloud Identity can also say Login when it is the only control.
                    if el.find_elements(By.XPATH, "./ancestor::*[@data-test-id='lc-loginwithidp']"):
                        continue
                    return el
                except StaleElementReferenceException:
                    continue
        except Exception:
            pass
        return None

    def _wait_for_login_button(self, timeout=4):
        """Login can appear a moment after the username and password fields."""
        end = time.time() + timeout
        while time.time() < end:
            btn = self._find_login_button()
            if btn is not None:
                return btn
            time.sleep(0.15)
        return self._find_login_button()

    def _find_idp_login_button(self):
        """The first SIS Login control. Live SIS labels the Cloud Identity
        button Login and puts data-test-id lc-loginwithidp on the PrimeNG host."""
        host = self._first_displayed(_IDP_SELS)
        btn = self._native_login_button(host)
        if btn is not None:
            return btn
        if (self._search_box_showing() or self._login_form_showing()
                or self._username_field_showing() or self._password_boxes()):
            return None
        try:
            for el in self.driver.find_elements(By.XPATH, "//button[normalize-space()='Login']"):
                try:
                    if el.is_displayed():
                        return el
                except StaleElementReferenceException:
                    continue
        except Exception:
            pass
        return None

    def _click_idp_login_once(self):
        """Click the first SIS Login button once. True when it was clicked."""
        if getattr(self, "_sis_idp_clicked", False):
            return False
        if not self._idp_login_showing():
            return False
        btn = self._find_idp_login_button()
        if btn is None:
            return False
        try:
            btn.click()
            self._sis_idp_clicked = True
            self.log("Clicked the SIS Login button.")
            return True
        except Exception:
            self.log("Could not click the SIS Login button.")
            return False

    def _fill_field(self, el, value):
        el.click()
        el.send_keys(Keys.CONTROL + "a")
        el.send_keys(Keys.DELETE)
        el.send_keys(value)

    def _click_continue_or_login(self, field):
        btn = self._wait_for_login_button()
        if btn is None:
            field.send_keys(Keys.ENTER)
        else:
            btn.click()

    def _fill_identifier_once(self):
        """Type the saved username on the email/username page and continue once."""
        if getattr(self, "_sis_identifier_continued", False):
            return False
        creds = self._decrypt_sis_login()
        if not creds:
            return False
        username, password = creds
        creds = None
        password = None
        user_el = self._first_displayed(_USER_SELS)
        if user_el is None:
            username = None
            return False
        try:
            self._fill_field(user_el, username)
            self._click_continue_or_login(user_el)
            self._sis_identifier_continued = True
            return True
        except Exception:
            self.log("Could not fill the SIS sign-in form.")
            return False
        finally:
            username = None

    def _fill_password_step_once(self):
        """Type the saved password on the password page and submit once. Never retries."""
        if getattr(self, "_sis_login_clicked", False):
            return False
        creds = self._decrypt_sis_login()
        if not creds:
            return False
        username, password = creds
        creds = None
        username = None
        pass_el = self._first_displayed(_PASS_SELS)
        if pass_el is None:
            password = None
            return False
        try:
            self._fill_field(pass_el, password)
            self._click_continue_or_login(pass_el)
            self._sis_login_clicked = True
            self.log("Filled the SIS sign-in form.")
            return True
        except Exception:
            self.log("Could not fill the SIS sign-in form.")
            return False
        finally:
            password = None

    def _wait_after_identifier(self, timeout=12):
        """After the username page: password, MFA, or the signed-in page."""
        end = time.time() + timeout
        while time.time() < end:
            def ready():
                return (self._password_step_showing() or self._login_form_showing()
                        or self._search_box_showing() or self._person_only_screen()
                        or self._left_login_form() or self._login_rejected())
            if self._with_login_poll_cache(ready):
                return
            time.sleep(0.15)

    def _submit_saved_credentials(self):
        """Fill whatever credential page is showing. Password is submitted once."""
        if not self._sis_credentials_saved():
            return False
        if self._login_form_showing():
            return self._fill_and_login_once()
        if self._identifier_showing():
            if not self._fill_identifier_once():
                return False
            self._wait_after_identifier()
            if self._person_only_screen() or self._login_rejected():
                return False
        if self._password_step_showing() or self._login_form_showing():
            if self._login_form_showing():
                return self._fill_and_login_once()
            return self._fill_password_step_once()
        return bool(getattr(self, "_sis_login_clicked", False))

    def _fill_and_login_once(self):
        """Decrypt, fill username and password, click Login once. Never retries.
        Returns True when Login was clicked."""
        if getattr(self, "_sis_login_clicked", False):
            return False
        creds = self._decrypt_sis_login()
        if not creds:
            return False
        username, password = creds
        creds = None
        user_el = self._first_displayed(_USER_SELS)
        pass_el = self._first_displayed(_PASS_SELS)
        if user_el is None or pass_el is None:
            username = password = None
            return False
        try:
            user_el.click()
            user_el.send_keys(Keys.CONTROL + "a")
            user_el.send_keys(Keys.DELETE)
            user_el.send_keys(username)
            pass_el.click()
            pass_el.send_keys(Keys.CONTROL + "a")
            pass_el.send_keys(Keys.DELETE)
            pass_el.send_keys(password)
            # Look up Login after filling: the control can still be drawing, and
            # typing can replace a button found too early.
            btn = self._wait_for_login_button()
            if btn is None:
                pass_el.send_keys(Keys.ENTER)
            else:
                btn.click()
            self._sis_login_clicked = True
            self.log("Filled the SIS sign-in form.")
            return True
        except Exception:
            self.log("Could not fill the SIS sign-in form.")
            return False
        finally:
            username = password = None

    def _left_login_form(self):
        """True when the password form is gone and SIS is not on a person-only screen.
        The search box may still be hidden until Nursing Mode is switched on."""
        if (self._login_form_showing() or self._credential_screen_showing()
                or self._idp_login_showing() or self._person_only_screen()
                or self._login_rejected()):
            return False
        if self._search_box_showing():
            return True
        if self._signed_out():
            return False
        return bool(self._account_control() or "mode:" in self._page_text().lower()
                    or self._shown("#mode"))

    def _after_login_click(self, timeout=15):
        """'ready', 'person', or 'rejected' after Login was clicked once."""
        def outcome():
            if self._search_box_showing() or self._left_login_form():
                return "ready"
            if self._login_rejected():
                return "rejected"
            if self._person_only_screen():
                return "person"
            if (self._login_form_showing() or self._identifier_showing()
                    or self._password_step_showing() or self._idp_login_showing()):
                return None
            return None

        end = time.time() + timeout
        while time.time() < end:
            got = self._with_login_poll_cache(outcome)
            if got:
                return got
            time.sleep(0.15)
        if self._with_login_poll_cache(
                lambda: self._search_box_showing() or self._left_login_form()):
            return "ready"
        if self._with_login_poll_cache(self._login_rejected):
            return "rejected"
        return "person"

    def _account_control(self):
        """The top-right account control, or None."""
        def read():
            el = self._first_displayed((
                "#account-control", "[data-test-id='account-control']",
                "[data-test-id='user-menu']", "[aria-label='Account']",
                "[aria-label*='account' i]", "[aria-label*='user menu' i]"))
            if el is not None:
                return el
            try:
                return self.driver.execute_script("""
                    var shown = function (e) {
                        if (!e) return false;
                        var st = window.getComputedStyle(e);
                        return st.display !== 'none' && st.visibility !== 'hidden'
                            && e.getClientRects().length > 0;
                    };
                    var w = window.innerWidth || 1200, h = window.innerHeight || 800;
                    var best = null, bestScore = -1;
                    var nodes = document.querySelectorAll(
                        'button, a, [role="button"], [aria-haspopup], .user-menu, .account');
                    for (var i = 0; i < nodes.length; i++) {
                        var e = nodes[i];
                        if (!shown(e)) continue;
                        var r = e.getBoundingClientRect();
                        if (r.top > 90 || r.right < w * 0.55) continue;
                        var label = ((e.getAttribute('aria-label') || '') + ' ' + (e.innerText || '')
                                     + ' ' + (e.id || '')).toLowerCase();
                        var score = r.right + (label.match(/account|user|profile|nurse/) ? 400 : 0);
                        if (score > bestScore) { bestScore = score; best = e; }
                    }
                    return best;
                """)
            except Exception:
                return None
        return self._login_read("account", read)

    def _switch_nursing_button(self):
        try:
            for el in self.driver.find_elements(
                    By.XPATH, "//*[normalize-space()='Switch to Nursing Mode']"):
                try:
                    if el.is_displayed():
                        return el
                except StaleElementReferenceException:
                    continue
        except Exception:
            pass
        return None

    def _ensure_nursing_mode(self, ask_person=True):
        """If not already in Nursing Mode, open the account control and switch.
        True when the patient search box is available afterwards."""
        if not self.driver:
            return False
        control = self._account_control()
        switch = self._switch_nursing_button()
        if switch is None and control is not None:
            try:
                control.click()
                time.sleep(0.3)
            except Exception:
                control = None
            switch = self._switch_nursing_button()
        if switch is not None:
            try:
                switch.click()
                time.sleep(0.3)
            except Exception:
                switch = None
        ready = False
        try:
            WebDriverWait(self.driver, 8).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, "input[role='searchbox']")))
            ready = True
        except Exception:
            ready = self._search_box_showing()
        if ready and (switch is not None or self._switch_nursing_button() is None):
            if switch is not None:
                self.log("Switched to Nursing Mode.")
            return True
        if ask_person:
            self.log("Switch to Nursing Mode in Chrome if needed.")
        return ready

    def _person_wait_reason(self):
        text = self._page_text().lower()
        url = self._page_url()
        if self._org_picker_showing():
            return "SIS is asking which center to open. Pick the center in Chrome."
        if any(s in url for s in ("/u/mfa", "/mfa", "okta.com")) or any(
                m in text for m in ("verification code", "authenticator", "multi-factor",
                                    "two-factor", "one-time code")):
            return "Finish MFA in Chrome (needed the first time or on a new browser)."
        if self._idp_login_showing():
            return "Finish Cloud Identity sign-in in Chrome."
        if "auth0.com" in url or "accounts.google" in url:
            return "Finish MFA in Chrome (needed the first time or on a new browser)."
        if "new password" in text or "password expired" in text or len(self._password_boxes()) >= 2:
            return "SIS is asking for a new password. Finish that in Chrome."
        if "locked" in text or "inactive" in text:
            return "SIS says this account cannot sign in. Check it in Chrome."
        if self._login_rejected():
            return "SIS did not accept the saved sign-in. Sign in yourself in Chrome."
        return "Please log in to SIS Complete, Switch to Nursing Mode"

    def _prepare_sis_session(self):
        """After Chrome is on SIS: reuse a signed-in profile, or fill login once,
        then switch to Nursing Mode. Person-only screens are left for the user."""
        self._sis_login_clicked = False
        self._sis_idp_clicked = False
        self._sis_identifier_continued = False
        if not self.driver:
            return "need_person"
        try:
            self._wait_login_or_session()
        except Exception:
            return "need_person"
        try:
            if (self._search_box_showing() or self._left_login_form()) and not self._signed_out():
                self._ensure_nursing_mode(ask_person=True)
                return "ready" if self._search_box_showing() else "need_person"
            if self._idp_login_showing():
                self._click_idp_login_once()
                self._wait_login_or_session()
            if self._idp_login_showing() and not self._credential_screen_showing():
                self.log(self._person_wait_reason())
                return "need_person"
            if self._person_only_screen():
                self.log(self._person_wait_reason())
                return "need_person"
            if self._credential_screen_showing() and self._sis_credentials_saved():
                submitted = self._submit_saved_credentials()
                if submitted or getattr(self, "_sis_login_clicked", False):
                    outcome = self._after_login_click()
                    if outcome == "ready":
                        self._ensure_nursing_mode(ask_person=True)
                        return "ready" if self._search_box_showing() else "need_person"
                    self.log(self._person_wait_reason())
                    return "need_person"
                if self._person_only_screen() or self._login_rejected():
                    self.log(self._person_wait_reason())
                    return "need_person"
            if self._search_box_showing():
                self._ensure_nursing_mode(ask_person=True)
                return "ready"
            self.log("Please log in to SIS Complete, Switch to Nursing Mode")
            return "need_person"
        except Exception:
            self.log("Please log in to SIS Complete, Switch to Nursing Mode")
            return "need_person"

    def _try_auto_sign_in(self):
        """Mid-run timeout: fill login once if the password page is showing.
        True when SIS is usable afterwards (search box). Never retries a reject."""
        try:
            if (self._search_box_showing() or self._left_login_form()) and not self._signed_out():
                self._ensure_nursing_mode(ask_person=False)
                return self._search_box_showing()
            if self._login_rejected():
                return False
            self._sis_login_clicked = False
            self._sis_idp_clicked = False
            self._sis_identifier_continued = False
            if self._idp_login_showing():
                self._click_idp_login_once()
                self._wait_login_or_session()
            if self._idp_login_showing() and not self._credential_screen_showing():
                return False
            if self._person_only_screen():
                return False
            if not (self._credential_screen_showing() or self._signed_out()):
                return False
            if not self._sis_credentials_saved() and not self._credential_screen_showing():
                return False
            if self._signed_out() and not self._credential_screen_showing():
                self._wait_login_or_session()
            if self._credential_screen_showing() and self._sis_credentials_saved():
                if not self._submit_saved_credentials():
                    return False
                outcome = self._after_login_click()
                if outcome != "ready":
                    return False
            if self._person_only_screen():
                return False
            if self._search_box_showing() or self._left_login_form() or not self._signed_out():
                self._ensure_nursing_mode(ask_person=True)
            return self._search_box_showing() and not self._person_only_screen()
        except Exception:
            return False
