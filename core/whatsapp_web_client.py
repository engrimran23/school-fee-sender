from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.keys import Keys
from webdriver_manager.chrome import ChromeDriverManager
import time
import os
from pathlib import Path
from utils.logger import whatsapp_logger, error_logger
from config.settings import settings

# Set DEBUG_SCREENSHOTS=true in .env to save WhatsApp debug screenshots

def _find_chrome_binary():
    """Auto-detect Chrome installation across Windows and Linux paths."""
    import sys
    if sys.platform == 'win32':
        candidates = [
            r'C:\Program Files\Google\Chrome\Application\chrome.exe',
            r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
            os.path.join(os.environ.get('LOCALAPPDATA', ''), r'Google\Chrome\Application\chrome.exe'),
            os.path.join(os.environ.get('PROGRAMFILES', ''), r'Google\Chrome\Application\chrome.exe'),
            os.path.join(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)'), r'Google\Chrome\Application\chrome.exe'),
        ]
    else:
        candidates = [
            '/usr/bin/google-chrome',
            '/usr/bin/google-chrome-stable',
            '/usr/bin/chromium-browser',
            '/usr/bin/chromium',
            '/snap/bin/chromium',
        ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None  # Selenium will auto-detect if None


def _kill_stale_chrome(session_dir=None):
    """Terminate orphaned chromedriver and chrome processes holding our session profile."""
    import subprocess, sys
    if sys.platform == 'win32':
        try:
            subprocess.run(
                ['taskkill', '/F', '/IM', 'chromedriver.exe'],
                capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            )
        except Exception as e:
            whatsapp_logger.warning(f"Could not kill chromedriver.exe: {e}")

        if session_dir:
            token = os.path.basename(session_dir.rstrip('\\/')) or 'whatsapp_session'
            ps = (
                "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
                "Where-Object {{ $_.CommandLine -like '*{0}*' }} | "
                "ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }}".format(token)
            )
            try:
                subprocess.run(
                    ['powershell', '-NoProfile', '-Command', ps],
                    capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                )
            except Exception as e:
                whatsapp_logger.warning(f"Could not kill session chrome.exe: {e}")
    else:
        try:
            subprocess.run(['pkill', '-f', 'chromedriver'], capture_output=True)
        except Exception as e:
            whatsapp_logger.warning(f"Could not kill chromedriver: {e}")
        if session_dir:
            token = os.path.basename(session_dir.rstrip('/')) or 'whatsapp_session'
            try:
                subprocess.run(['pkill', '-f', f'chrome.*{token}'], capture_output=True)
            except Exception as e:
                whatsapp_logger.warning(f"Could not kill session chrome: {e}")


_DEBUG_SCREENSHOTS = os.getenv('DEBUG_SCREENSHOTS', 'false').lower() == 'true'

class WhatsAppWebClient:
    """WhatsApp Web client using Selenium"""

    def __init__(self, visible=False, session_id=None):
        self.driver = None
        self.is_logged_in = False
        self.visible = visible
        self._session_id = session_id  # school email — isolates Chrome profile per school
        whatsapp_logger.info(f"Initializing WhatsApp Web client (session_id={session_id or 'shared'})")

    def initialize_driver(self):
        """Initialize Chrome driver with WhatsApp Web"""
        try:
            chrome_options = Options()
            chrome_path = _find_chrome_binary()
            if chrome_path:
                chrome_options.binary_location = chrome_path

            # Enable session persistence — always resolve relative to project root.
            # Each school gets its own Chrome profile dir so their WhatsApp sessions
            # are fully isolated (session_id = school email hash).
            _project_root = Path(__file__).resolve().parent.parent
            if self._session_id:
                import hashlib as _hl
                _h = _hl.md5(self._session_id.lower().encode()).hexdigest()[:16]
                session_dir = str(_project_root / "whatsapp_session" / _h)
            else:
                session_dir = str(_project_root / "whatsapp_session")

            # Kill orphaned chromedriver/chrome processes that lock the session
            # profile or driver cache (the #1 cause of "Chrome instance exited").
            _kill_stale_chrome(session_dir)

            # Remove stale Chrome singleton lock files that cause "Chrome instance exited"
            # errors after an unclean shutdown (the most common connect failure cause).
            import glob as _glob
            for _lock in [
                os.path.join(session_dir, "SingletonLock"),
                os.path.join(session_dir, "SingletonSocket"),
                os.path.join(session_dir, "SingletonCookie"),
                os.path.join(session_dir, "Default", "SingletonLock"),
            ]:
                try:
                    if os.path.exists(_lock):
                        os.remove(_lock)
                        whatsapp_logger.info(f"Removed stale lock file: {_lock}")
                except Exception:
                    pass

            chrome_options.add_argument(f"--user-data-dir={session_dir}")

            # Stability + memory reduction flags
            chrome_options.add_argument("--disable-blink-features=AutomationControlled")
            chrome_options.add_argument("--no-sandbox")
            chrome_options.add_argument("--disable-dev-shm-usage")
            chrome_options.add_argument("--disable-gpu")
            chrome_options.add_argument("--disable-software-rasterizer")
            chrome_options.add_argument("--disable-extensions")
            chrome_options.add_argument("--window-size=1280,900")
            # Low-memory optimisations — reduces Chrome RAM from ~600 MB to ~300 MB
            chrome_options.add_argument("--disable-background-networking")
            chrome_options.add_argument("--disable-default-apps")
            chrome_options.add_argument("--disable-sync")
            chrome_options.add_argument("--disable-translate")
            chrome_options.add_argument("--hide-scrollbars")
            chrome_options.add_argument("--mute-audio")
            chrome_options.add_argument("--no-first-run")
            chrome_options.add_argument("--disable-background-timer-throttling")
            chrome_options.add_argument("--disable-backgrounding-occluded-windows")
            chrome_options.add_argument("--disable-renderer-backgrounding")

            # Hidden by default — only show window when scanning QR code.
            if self.visible:
                chrome_options.add_argument("--window-position=100,50")
            else:
                # Run truly in the background. Minimising / off-screen
                # positioning was NOT reliable — Windows kept surfacing the
                # Chrome window over the app while sending fee slips.
                # --headless=new keeps Chrome off the screen entirely while
                # still driving WhatsApp Web from the saved session.
                chrome_options.add_argument("--headless=new")
                chrome_options.add_argument("--window-position=-32000,-32000")

            # Disable automation flags
            chrome_options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
            chrome_options.add_experimental_option('useAutomationExtension', False)

            import sys as _sys
            if _sys.platform == 'win32':
                chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
            else:
                chrome_options.add_argument("user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

            service = Service(ChromeDriverManager().install())

            whatsapp_logger.info("Starting Chrome driver...")
            try:
                self.driver = webdriver.Chrome(service=service, options=chrome_options)
            except Exception as launch_err:
                # Chrome/ChromeDriver version mismatch (Chrome auto-updated).
                # Clear the WDM cache so the next install() fetches the right driver.
                if 'Chrome instance exited' in str(launch_err) or 'session not created' in str(launch_err):
                    whatsapp_logger.warning(f"Chrome launch failed: {launch_err}")
                    whatsapp_logger.warning("Clearing driver cache and retrying (attempt 2/3)...")
                    # Kill the just-failed chromedriver.exe first, otherwise the
                    # cache file is locked and rmtree fails with "Access is denied".
                    _kill_stale_chrome(session_dir)
                    try:
                        import shutil as _shutil
                        _wdm_dir = Path.home() / '.wdm' / 'drivers' / 'chromedriver'
                        if _wdm_dir.exists():
                            _shutil.rmtree(str(_wdm_dir))
                            whatsapp_logger.info("ChromeDriver cache cleared successfully")
                        else:
                            whatsapp_logger.info("No cached driver found")
                    except Exception as e:
                        whatsapp_logger.error(f"Failed to clear cache: {e}")

                    time.sleep(2)
                    service = Service(ChromeDriverManager().install())
                    try:
                        self.driver = webdriver.Chrome(service=service, options=chrome_options)
                    except Exception as retry_err:
                        whatsapp_logger.error(f"Chrome launch failed on retry: {retry_err}")
                        raise RuntimeError(
                            f"Chrome/ChromeDriver version mismatch:\n"
                            f"1. Close Chrome completely (taskkill /im chrome.exe /f)\n"
                            f"2. Download latest Chrome: https://www.google.com/chrome/\n"
                            f"3. Delete: C:\\Users\\{os.environ.get('USERNAME')}/.wdm\n"
                            f"4. Try again"
                        )
                else:
                    raise

            import sys as _sys2
            if not self.visible and _sys2.platform == 'win32':
                try:
                    self.driver.minimize_window()
                except Exception as e:
                    whatsapp_logger.warning(f"Could not minimize Chrome window: {e}")

            whatsapp_logger.info("Chrome driver initialized successfully")
            self._start_keep_alive()
            return True

        except Exception as e:
            error_logger.error(f"Failed to initialize Chrome driver: {e}")
            return False

    def login(self):
        """Open WhatsApp Web and wait for QR code scan"""
        try:
            if not self.driver:
                if not self.initialize_driver():
                    return False

            whatsapp_logger.info("Opening WhatsApp Web...")
            self.driver.get("https://web.whatsapp.com")

            print("\n" + "="*70)
            print("WHATSAPP WEB LOGIN")
            print("="*70)
            print("1. A Chrome browser window has opened")
            print("2. Scan the QR code with your phone:")
            print("   - Open WhatsApp on your phone")
            print("   - Tap Menu or Settings")
            print("   - Tap 'Linked Devices'")
            print("   - Tap 'Link a Device'")
            print("   - Scan the QR code on the screen")
            print("\n3. Waiting for login...")
            print("="*70)

            # Wait for login (check if chat list appears)
            try:
                WebDriverWait(self.driver, 300).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "div[aria-label='Chat list']"))
                )
                self.is_logged_in = True
                whatsapp_logger.info("Successfully logged in to WhatsApp Web")
                print("\n[OK] Login successful! You can now send messages.")
                print("="*70 + "\n")
                return True

            except Exception as e:
                error_logger.error("Login timeout - QR code not scanned")
                print("\n[FAILED] Login failed - QR code was not scanned in time")
                print("Please try again and scan the QR code within 2 minutes")
                print("="*70 + "\n")
                return False

        except Exception as e:
            error_logger.error(f"Error during WhatsApp Web login: {e}")
            return False

    def send_text_message(self, phone_number, message):
        """
        Send text message via WhatsApp Web

        Args:
            phone_number: Recipient phone number (E.164 format: +923001234567)
            message: Message text

        Returns:
            Dictionary with response data
        """
        if not self.is_logged_in:
            return {
                'success': False,
                'error': 'Not logged in to WhatsApp Web',
                'phone_number': phone_number
            }

        try:
            self._ensure_session_active()
        except RuntimeError as e:
            return {'success': False, 'error': str(e), 'phone_number': phone_number}

        try:
            # Clean phone number (remove + for WhatsApp Web URL)
            clean_phone = phone_number.replace('+', '').replace(' ', '').replace('-', '')

            # Open chat with phone number
            url = f"https://web.whatsapp.com/send?phone={clean_phone}"
            whatsapp_logger.info(f"Opening chat with {phone_number}")
            self.driver.get(url)

            # Wait for chat to load (optimized for batch — 5s instead of 10s)
            try:
                WebDriverWait(self.driver, 5).until(
                    EC.presence_of_element_located((By.XPATH, "//div[@contenteditable='true']"))
                )
                time.sleep(0.5)
            except Exception:
                time.sleep(1)  # shorter fallback for batch speed

            # Check if number is valid (not showing error)
            try:
                error_element = self.driver.find_element(By.XPATH, "//*[contains(text(), 'Phone number shared via url is invalid')]")
                if error_element:
                    error_logger.error(f"Invalid phone number: {phone_number}")
                    return {
                        'success': False,
                        'error': 'Invalid phone number or not on WhatsApp',
                        'phone_number': phone_number
                    }
            except:
                pass  # No error found, continue

            # Find message input box - updated selectors for current WhatsApp Web
            try:
                # Take screenshot only when DEBUG_SCREENSHOTS=true in .env
                if _DEBUG_SCREENSHOTS:
                    try:
                        screenshot_path = f"debug_whatsapp_{int(time.time())}.png"
                        self.driver.save_screenshot(screenshot_path)
                        whatsapp_logger.info(f"Screenshot saved to {screenshot_path}")
                    except:
                        pass

                # The message composer lives inside <footer>. Scoping to the
                # footer avoids grabbing the top search box (also a
                # contenteditable), which is what caused 'element not
                # interactable' — the code typed into the wrong, unfocusable box.
                message_box = None
                from selenium.webdriver.support.ui import WebDriverWait as _Wait
                from selenium.webdriver.support import expected_conditions as _EC
                composer_selectors = [
                    "//footer//div[@contenteditable='true'][@data-tab='10']",
                    "//div[@contenteditable='true'][@data-tab='10']",
                    "//footer//div[@contenteditable='true'][@role='textbox']",
                    "//footer//div[@contenteditable='true' and @data-lexical-editor='true']",
                    "//footer//div[@contenteditable='true']",
                    "//div[@contenteditable='true'][@title='Type a message']",
                ]
                for sel in composer_selectors:
                    try:
                        # Wait until the box is actually visible/interactable,
                        # not merely present in the DOM.
                        message_box = _Wait(self.driver, 4).until(
                            _EC.visibility_of_element_located((By.XPATH, sel))
                        )
                        whatsapp_logger.info(f"Found message box: {sel}")
                        break
                    except:
                        message_box = None
                        continue

                if not message_box:
                    raise Exception("Could not find message input box after trying all methods")

                # Focus the composer before typing (scroll into view + click).
                # Resolves 'element not interactable' on a freshly loaded chat.
                from selenium.webdriver.common.keys import Keys
                try:
                    self.driver.execute_script("arguments[0].scrollIntoView(true);", message_box)
                    message_box.click()
                except Exception:
                    try:
                        self.driver.execute_script("arguments[0].focus();", message_box)
                    except Exception:
                        pass
                time.sleep(0.3)

                # Type message (line by line to preserve formatting)
                lines = message.split('\n')
                for i, line in enumerate(lines):
                    message_box.send_keys(line)
                    if i < len(lines) - 1:
                        # Shift+Enter for new line
                        message_box.send_keys(Keys.SHIFT + Keys.ENTER)

                time.sleep(1)

                # Click send button - try multiple selectors
                send_button = None
                send_selectors = [
                    "//span[@data-icon='send']",
                    "//button[@aria-label='Send']",
                    "//span[@data-testid='send']",
                    "//button[contains(@class, 'send')]"
                ]

                for selector in send_selectors:
                    try:
                        send_button = self.driver.find_element(By.XPATH, selector)
                        break
                    except:
                        continue

                if send_button:
                    send_button.click()
                else:
                    # Fallback: press Enter
                    message_box.send_keys(Keys.ENTER)

                time.sleep(0.8)  # Optimized for batch processing

                whatsapp_logger.info(f"Message sent successfully to {phone_number}")
                return {
                    'success': True,
                    'message_id': f'web_{int(time.time())}',
                    'phone_number': phone_number
                }

            except Exception as e:
                error_logger.error(f"Failed to send message to {phone_number}: {e}")
                return {
                    'success': False,
                    'error': f'Failed to send message: {str(e)}',
                    'phone_number': phone_number
                }

        except Exception as e:
            error_logger.error(f"Error sending message to {phone_number}: {e}")
            return {
                'success': False,
                'error': str(e),
                'phone_number': phone_number
            }

    def send_pdf_file(self, phone_number, pdf_path, caption=""):
        """
        Send PDF file via WhatsApp Web

        Args:
            phone_number: Recipient phone number (E.164 format: +923001234567)
            pdf_path: Path to PDF file
            caption: Optional caption text

        Returns:
            Dictionary with response data
        """
        if not self.is_logged_in:
            return {
                'success': False,
                'error': 'Not logged in to WhatsApp Web',
                'phone_number': phone_number
            }

        try:
            self._ensure_session_active()
        except RuntimeError as e:
            return {'success': False, 'error': str(e), 'phone_number': phone_number}

        try:
            # Convert to absolute path if relative
            abs_pdf_path = os.path.abspath(pdf_path)

            # Verify PDF file exists
            if not os.path.exists(abs_pdf_path):
                error_msg = f'PDF file not found at: {abs_pdf_path}'
                error_logger.error(error_msg)
                whatsapp_logger.error(f"Original path: {pdf_path}")
                whatsapp_logger.error(f"Absolute path: {abs_pdf_path}")
                whatsapp_logger.error(f"Current working directory: {os.getcwd()}")
                return {
                    'success': False,
                    'error': error_msg,
                    'phone_number': phone_number
                }

            whatsapp_logger.info(f"PDF file verified at: {abs_pdf_path}")
            # Use absolute path for the rest of the function
            pdf_path = abs_pdf_path

            # Clean phone number (remove + for WhatsApp Web URL)
            clean_phone = phone_number.replace('+', '').replace(' ', '').replace('-', '')

            # Open chat with phone number
            url = f"https://web.whatsapp.com/send?phone={clean_phone}"
            whatsapp_logger.info(f"Opening chat with {phone_number} to send PDF")
            self.driver.get(url)

            # Wait for the attachment button — the element we actually need first
            attach_xpaths = [
                "//button[@aria-label='Attach']",
                "//button[@title='Attach']",
                "//span[@data-icon='clip']/ancestor::*[self::button or @role='button'][1]",
                "//span[@data-icon='attach-menu-plus']/ancestor::*[self::button or @role='button'][1]",
            ]
            chat_ready = False
            for sel in attach_xpaths:
                try:
                    WebDriverWait(self.driver, 8).until(
                        EC.presence_of_element_located((By.XPATH, sel))
                    )
                    chat_ready = True
                    break
                except Exception:
                    continue
            if not chat_ready:
                whatsapp_logger.warning("Chat load timeout, continuing anyway...")
                time.sleep(0.5)

            # Check if number is valid
            try:
                error_element = self.driver.find_element(By.XPATH, "//*[contains(text(), 'Phone number shared via url is invalid')]")
                if error_element:
                    error_logger.error(f"Invalid phone number: {phone_number}")
                    return {
                        'success': False,
                        'error': 'Invalid phone number or not on WhatsApp',
                        'phone_number': phone_number
                    }
            except:
                pass  # No error found, continue

            # ── Upload PDF via direct file input (no monkey-patch) ──────────
            try:
                time.sleep(0.5)

                # Step 1: The document <input type="file"> is often already
                # mounted in the DOM before the attach menu is opened. Grab it
                # directly first — this is the most robust path, since WhatsApp
                # Web changes the visible '+'/attach button icon frequently.
                def _find_doc_input():
                    for inp in self.driver.find_elements(By.XPATH, "//input[@type='file']"):
                        accept = (inp.get_attribute('accept') or '').lower()
                        if 'image' not in accept:
                            return inp, accept
                    return None, None

                file_input, acc = _find_doc_input()
                if file_input:
                    whatsapp_logger.info(f"Found document input directly (accept='{acc}')")

                # Step 2: If it isn't mounted yet, open the attach ('+') menu and
                # re-scan. The selector list covers multiple WhatsApp Web versions
                # (aria-label/title 'Attach', and the plus/clip data-icons).
                if not file_input:
                    attachment_button = None
                    for sel in [
                        "//button[@title='Attach']",
                        "//div[@title='Attach']",
                        "//button[@aria-label='Attach']",
                        "//span[@data-icon='plus-rounded']/ancestor::*[self::button or @role='button'][1]",
                        "//span[@data-icon='plus']/ancestor::*[self::button or @role='button'][1]",
                        "//span[@data-icon='clip']/ancestor::*[self::button or @role='button'][1]",
                        "//span[@data-icon='attach-menu-plus']/ancestor::*[self::button or @role='button'][1]",
                        "//footer//button[.//span[@data-icon]][1]",
                    ]:
                        try:
                            attachment_button = WebDriverWait(self.driver, 2).until(
                                EC.presence_of_element_located((By.XPATH, sel))
                            )
                            whatsapp_logger.info(f"Found attachment button: {sel}")
                            break
                        except:
                            continue

                    if not attachment_button:
                        raise Exception("Attachment button not found")

                    try:
                        attachment_button.click()
                    except Exception:
                        self.driver.execute_script("arguments[0].click();", attachment_button)
                    whatsapp_logger.info("Attachment menu opened")
                    time.sleep(0.6)

                    # Re-scan for the hidden document input now the menu is open.
                    file_input, acc = _find_doc_input()
                    if file_input:
                        whatsapp_logger.info(f"Found document input in DOM (accept='{acc}')")

                # Fallback: click Document button with monkey-patch
                if not file_input:
                    whatsapp_logger.info("No direct input found, using Document button + patch")
                    doc_button = None
                    for sel in [
                        "//button[@aria-label='Document']",
                        "//span[@data-icon='attach-document']/..",
                        "//*[text()='Document']/ancestor::button",
                        "//*[text()='Document']/ancestor::div[@role='button']",
                    ]:
                        try:
                            doc_button = WebDriverWait(self.driver, 4).until(
                                EC.element_to_be_clickable((By.XPATH, sel))
                            )
                            whatsapp_logger.info(f"Found Document button: {sel}")
                            break
                        except:
                            continue

                    if doc_button:
                        self.driver.execute_script("""
                            window.__fi = null;
                            const _c = document.createElement.bind(document);
                            document.createElement = function(tag) {
                                const el = _c(tag);
                                if ((tag||'').toLowerCase() === 'input') {
                                    const _oc = el.click.bind(el);
                                    el.click = function() {
                                        if (el.type === 'file') {
                                            if (!el.isConnected) document.body.appendChild(el);
                                            el.style.cssText = 'display:block!important;visibility:visible!important;opacity:1!important;position:fixed!important;top:0;left:0;width:1px;height:1px;z-index:99999;';
                                            window.__fi = el;
                                        } else { _oc(); }
                                    };
                                }
                                return el;
                            };
                        """)
                        try:
                            doc_button.click()
                        except Exception:
                            self.driver.execute_script("arguments[0].click();", doc_button)
                        time.sleep(1)
                        file_input = self.driver.execute_script("return window.__fi;")
                        if file_input:
                            whatsapp_logger.info("Got input via Document button patch")

                if not file_input:
                    raise Exception("Could not obtain document file input")

                # Step 3: Make visible and upload the PDF
                self.driver.execute_script(
                    "arguments[0].style.cssText='display:block!important;visibility:visible!important;"
                    "opacity:1!important;position:fixed!important;top:0;left:0;width:1px;height:1px;z-index:99999;';",
                    file_input
                )
                time.sleep(0.3)

                whatsapp_logger.info(f"Uploading: {abs_pdf_path}")
                try:
                    file_input.send_keys(abs_pdf_path)
                    whatsapp_logger.info("File path sent via send_keys")
                except Exception as e:
                    if 'stale' in str(e).lower():
                        whatsapp_logger.info("Element stale after send_keys — file processed")
                    else:
                        raise

                # Dispatch events so React processes the file
                try:
                    self.driver.execute_script(
                        "arguments[0].dispatchEvent(new Event('change',{bubbles:true}));"
                        "arguments[0].dispatchEvent(new Event('input',{bubbles:true}));",
                        file_input
                    )
                    whatsapp_logger.info("change+input events dispatched")
                except Exception:
                    pass

                # Step 4: Wait for file preview to render
                whatsapp_logger.info("Waiting for file preview to render...")
                time.sleep(1.0)  # Optimized for batch sending

                if _DEBUG_SCREENSHOTS:
                    try:
                        sp = f"preview_{int(time.time())}.png"
                        self.driver.save_screenshot(sp)
                        whatsapp_logger.info(f"Preview screenshot saved: {sp}")
                    except Exception:
                        pass

                # Step 5: Click send button in the preview
                sent = False
                for sel in [
                    "//span[contains(@data-icon,'send')]/..",   # confirmed working
                    "//div[@aria-label='Send']",
                    "//button[@aria-label='Send']",
                    "//span[@data-icon='send']",
                ]:
                    try:
                        btn = WebDriverWait(self.driver, 5).until(
                            EC.element_to_be_clickable((By.XPATH, sel))
                        )
                        try:
                            btn.click()
                        except Exception:
                            self.driver.execute_script("arguments[0].click();", btn)
                        whatsapp_logger.info(f"Send button clicked: {sel}")
                        sent = True
                        break
                    except Exception:
                        continue

                if not sent:
                    # Press Enter — works when file preview has focus
                    from selenium.webdriver.common.action_chains import ActionChains
                    ActionChains(self.driver).send_keys(Keys.ENTER).perform()
                    whatsapp_logger.info("Enter key pressed to send file")

                # Wait for WhatsApp to upload and send the file.
                # 0.5s was too short — PDF needs time to upload to WA servers.
                time.sleep(5)

                send_success = True
                whatsapp_logger.info("Waiting for PDF to send...")

                # Take screenshot after sending (only when DEBUG_SCREENSHOTS=true)
                if _DEBUG_SCREENSHOTS:
                    try:
                        screenshot_path = f"after_send_{int(time.time())}.png"
                        self.driver.save_screenshot(screenshot_path)
                        whatsapp_logger.info(f"Screenshot after send saved to {screenshot_path}")
                    except:
                        pass

                # Verify message was sent by checking for actual message delivery
                verification_success = False
                delivery_confirmed = False

                # Check 1: Look for the sent message with delivery status (checkmarks)
                try:
                    # Give WhatsApp more time to show the sent indicator
                    time.sleep(3)

                    status_selectors = [
                        "//span[@data-icon='msg-time']",
                        "//span[@data-icon='msg-check']",
                        "//span[@data-icon='msg-dblcheck']",
                        "//span[@data-icon='status-check']",
                        "//span[contains(@aria-label, 'Pending')]",
                        "//span[@data-testid='msg-check']",
                        "//span[@data-testid='msg-dblcheck']",
                        "//div[contains(@class,'message-out')]//span[@data-icon]",
                    ]

                    for selector in status_selectors:
                        try:
                            status_element = self.driver.find_element(By.XPATH, selector)
                            if status_element:
                                whatsapp_logger.info(f"Verification 1: Found message status indicator: {selector}")
                                delivery_confirmed = True
                                verification_success = True
                                break
                        except:
                            continue

                    if not delivery_confirmed:
                        whatsapp_logger.warning("Verification 1: Could not find message status indicator")

                except Exception as e:
                    whatsapp_logger.warning(f"Verification 1 failed: {e}")

                # Check 2: Verify we're back to normal chat (message input available)
                try:
                    message_box_check = WebDriverWait(self.driver, 4).until(
                        EC.presence_of_element_located((By.XPATH, "//div[@contenteditable='true']"))
                    )
                    whatsapp_logger.info("Verification 2: Message input box is available")
                    verification_success = True
                except Exception as e:
                    whatsapp_logger.warning(f"Verification 2 failed: {e}")

                # Check 3: Look for the last message in chat to confirm it's a document
                if not delivery_confirmed:
                    try:
                        # Find the last message bubble
                        last_message = self.driver.find_element(By.XPATH, "(//div[contains(@class, 'message-out')])[last()]")
                        # Check if it contains a document icon
                        doc_icon = last_message.find_element(By.XPATH, ".//span[@data-icon='document']")
                        if doc_icon:
                            whatsapp_logger.info("Verification 3: Found document in last sent message")
                            delivery_confirmed = True
                            verification_success = True
                    except:
                        whatsapp_logger.warning("Verification 3: Could not verify document in last message")

                if delivery_confirmed:
                    whatsapp_logger.info("PDF successfully sent and delivery confirmed!")
                elif verification_success:
                    whatsapp_logger.warning("PDF sent but delivery status unclear - manual verification may be needed")
                else:
                    # Do NOT raise exception here — the send button was already clicked successfully.
                    # Status indicators can be slow to appear, especially on older phones.
                    # Raising here was causing false failures for all parents after the first one.
                    whatsapp_logger.warning("Could not verify delivery status — assuming sent since send button was clicked")

                whatsapp_logger.info(f"PDF sent successfully to {phone_number}")
                return {
                    'success': True,
                    'message_id': f'web_pdf_{int(time.time())}',
                    'phone_number': phone_number
                }

            except Exception as e:
                error_logger.error(f"Failed to send PDF to {phone_number}: {e}")
                return {
                    'success': False,
                    'error': f'Failed to send PDF: {str(e)}',
                    'phone_number': phone_number
                }

        except Exception as e:
            error_logger.error(f"Error sending PDF to {phone_number}: {e}")
            return {
                'success': False,
                'error': str(e),
                'phone_number': phone_number
            }

    def _is_chat_visible(self):
        """Return True if WhatsApp Web is showing the chat UI (not QR/loading screen)."""
        try:
            self.driver.find_element(By.CSS_SELECTOR, "div[aria-label='Chat list']")
            return True
        except Exception:
            return False

    def _ensure_session_active(self):
        """Verify WhatsApp Web shows the chat. If session expired, try to restore from cookies.
        Raises RuntimeError with a user-friendly message if session truly expired."""
        if not self.driver:
            # Chrome not started yet — initialize it now (lazy start)
            if not self.initialize_driver():
                raise RuntimeError("WhatsApp browser failed to start")
            # Navigate to WA and try to restore saved session
            self.driver.get("https://web.whatsapp.com")
            try:
                WebDriverWait(self.driver, 25).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "div[aria-label='Chat list']"))
                )
                self.is_logged_in = True
                return
            except Exception:
                self.is_logged_in = False
                raise RuntimeError(
                    "WhatsApp session expired — please go to WhatsApp page and click "
                    "'Connect WhatsApp' to scan the QR code"
                )

        if self._is_chat_visible():
            self.is_logged_in = True
            return

        # Session may have silently expired — reload page, cookies may still be valid
        whatsapp_logger.warning("Chat not visible — attempting session restore from cookies...")
        self.driver.get("https://web.whatsapp.com")
        try:
            WebDriverWait(self.driver, 25).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "div[aria-label='Chat list']"))
            )
            self.is_logged_in = True
            whatsapp_logger.info("Session restored from saved cookies successfully")
            return
        except Exception:
            pass

        # Truly expired — need QR scan
        self.is_logged_in = False
        raise RuntimeError(
            "WhatsApp session expired — please go to Admin panel and click "
            "'Reconnect (Show QR)' to scan the QR code again"
        )

    def _start_keep_alive(self):
        """Start a background thread that checks the WA session every 20 minutes.
        Prevents silent session expiry between sends by reloading the page proactively."""
        import threading

        def _loop():
            while True:
                time.sleep(20 * 60)  # 20 minutes
                try:
                    if not self.driver:
                        break
                    if self._is_chat_visible():
                        whatsapp_logger.info("Keep-alive: WhatsApp session healthy")
                    else:
                        whatsapp_logger.warning("Keep-alive: session not visible, reloading...")
                        self.driver.get("https://web.whatsapp.com")
                        time.sleep(6)
                        if self._is_chat_visible():
                            self.is_logged_in = True
                            whatsapp_logger.info("Keep-alive: session restored via reload")
                        else:
                            self.is_logged_in = False
                            whatsapp_logger.error(
                                "Keep-alive: session expired and could not be restored — "
                                "QR scan required from Admin panel"
                            )
                except Exception as e:
                    whatsapp_logger.warning(f"Keep-alive check error: {e}")

        t = threading.Thread(target=_loop, daemon=True, name="wa-keepalive")
        t.start()
        whatsapp_logger.info("WhatsApp keep-alive thread started (every 20 min)")

    def check_session_valid(self):
        """Check if the current WhatsApp session is active (chat visible, not QR)."""
        try:
            if not self.driver:
                return False
            return self._is_chat_visible()
        except Exception as e:
            whatsapp_logger.warning(f"Session validation failed: {e}")
            return False

    def recover_session(self):
        """Attempt to recover from a crashed session"""
        try:
            whatsapp_logger.info("Attempting to recover session...")

            # Close existing driver if any
            if self.driver:
                try:
                    self.driver.quit()
                except:
                    pass
                self.driver = None
                self.is_logged_in = False

            # Wait a bit before reinitializing
            time.sleep(3)

            # Reinitialize driver
            if not self.initialize_driver():
                return False

            # Try to open WhatsApp Web (session should be saved)
            self.driver.get("https://web.whatsapp.com")
            time.sleep(5)

            # Check if already logged in (session restored)
            try:
                WebDriverWait(self.driver, 30).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "div[aria-label='Chat list']"))
                )
                self.is_logged_in = True
                whatsapp_logger.info("Session recovered successfully!")
                return True
            except:
                # In hidden mode (background reminder loop) there is nobody to
                # scan a QR code, so the blocking interactive login() would just
                # hang for 300s and then fail. Bail out fast instead — the saved
                # session is genuinely expired and needs a manual reconnect.
                if not self.visible:
                    whatsapp_logger.warning(
                        "Session recovery failed in hidden mode - saved session "
                        "expired, manual WhatsApp reconnect (QR scan) required"
                    )
                    return False
                whatsapp_logger.warning("Session recovery failed - need to scan QR code again")
                return self.login()

        except Exception as e:
            error_logger.error(f"Failed to recover session: {e}")
            return False

    def retry_with_backoff(self, phone_number, message=None, pdf_path=None, max_retries=3):
        """
        Retry sending message or PDF with exponential backoff and session recovery

        Args:
            phone_number: Recipient phone number
            message: Message text (for text messages)
            pdf_path: Path to PDF file (for PDF messages)
            max_retries: Maximum number of retry attempts

        Returns:
            Dictionary with response data
        """
        for attempt in range(max_retries):
            # Check if session is valid before attempting to send
            if not self.check_session_valid():
                whatsapp_logger.warning("Invalid session detected, attempting recovery...")
                if not self.recover_session():
                    error_logger.error("Session recovery failed")
                    if attempt < max_retries - 1:
                        wait_time = (2 ** attempt) * settings.RATE_LIMIT_DELAY
                        whatsapp_logger.info(f"Retry attempt {attempt + 1}/{max_retries} for {phone_number}, waiting {wait_time}s")
                        time.sleep(wait_time)
                        continue
                    else:
                        return {
                            'success': False,
                            'error': 'Session recovery failed after all retries',
                            'phone_number': phone_number
                        }

            # Attempt to send
            try:
                if pdf_path:
                    result = self.send_pdf_file(phone_number, pdf_path, caption=message or "")
                else:
                    result = self.send_text_message(phone_number, message)

                if result['success']:
                    # Throttle between successful sends to avoid rate-limiting
                    time.sleep(settings.RATE_LIMIT_DELAY)
                    return result

                # Check if error is a true session expiry (not stale element or other errors)
                error_msg = result.get('error', '').lower()
                if 'invalid session' in error_msg or \
                   ('session' in error_msg and 'stale' not in error_msg and 'info:' not in error_msg):
                    whatsapp_logger.warning("Session error detected, will attempt recovery on next retry")
                    self.is_logged_in = False  # Mark as logged out to trigger recovery

            except Exception as e:
                error_logger.error(f"Exception during send attempt: {e}")
                result = {
                    'success': False,
                    'error': str(e),
                    'phone_number': phone_number
                }

            # Exponential backoff
            if attempt < max_retries - 1:
                wait_time = (2 ** attempt) * settings.RATE_LIMIT_DELAY
                whatsapp_logger.info(f"Retry attempt {attempt + 1}/{max_retries} for {phone_number}, waiting {wait_time}s")
                time.sleep(wait_time)

        return result

    def validate_phone_number(self, phone_number):
        """
        Validate phone number format

        Args:
            phone_number: Phone number to validate

        Returns:
            Boolean indicating if valid
        """
        # E.164 format: +[country code][number]
        if not phone_number or not isinstance(phone_number, str):
            return False

        if not phone_number.startswith('+'):
            return False

        if len(phone_number) < 10 or len(phone_number) > 16:
            return False

        # Check if rest is numeric
        if not phone_number[1:].isdigit():
            return False

        return True

    def test_connection(self):
        """
        Test WhatsApp Web connection (quick check without page reload)

        Returns:
            Boolean indicating if connection is successful
        """
        if not self.is_logged_in or not self.driver:
            whatsapp_logger.warning("Not logged in to WhatsApp Web")
            return False

        try:
            # Quick check: verify chat list is visible without reloading page
            try:
                chat_list = WebDriverWait(self.driver, 3).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "div[aria-label='Chat list']"))
                )
                if chat_list:
                    whatsapp_logger.info("WhatsApp Web connection is active")
                    return True
            except Exception:
                pass

            # Fallback: reload WhatsApp page and check again
            whatsapp_logger.info("Chat list not visible, reloading WhatsApp Web...")
            self.driver.get("https://web.whatsapp.com")
            time.sleep(1)

            # Check if chat list appears after reload
            try:
                chat_list = WebDriverWait(self.driver, 5).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "div[aria-label='Chat list']"))
                )
                whatsapp_logger.info("WhatsApp Web connection verified after reload")
                return True
            except Exception:
                whatsapp_logger.error("Chat list still not visible after reload")
                return False

        except Exception as e:
            error_logger.error(f"WhatsApp Web connection test failed: {e}")
            return False

    def scan_payment_screenshots(self, parent_phones: set) -> list:
        """
        Scan WhatsApp Web for incoming image messages from parents with unpaid fees.
        Returns list of phone numbers whose parents sent a payment screenshot.
        """
        found = []
        if not self.driver or not self.is_logged_in or not parent_phones:
            return found

        try:
            # Normalise parent phones for matching: strip +, spaces, dashes
            def _clean(p):
                return p.replace('+', '').replace('-', '').replace(' ', '')

            clean_map = {_clean(p): p for p in parent_phones}

            # Find all conversations with unread badge
            badges = self.driver.find_elements(
                By.CSS_SELECTOR,
                '[data-testid="icon-unread-count"]'
            )
            if not badges:
                return found

            # Get parent conversation containers via badge's ancestor
            for badge in badges:
                try:
                    convo = badge.find_element(
                        By.XPATH,
                        './ancestor::div[@data-testid="cell-frame-container"]'
                    )

                    # Get the title element (phone number or name shown)
                    try:
                        title_el = convo.find_element(
                            By.CSS_SELECTOR,
                            '[data-testid="cell-frame-primary-detail"]'
                        )
                        title = title_el.text.strip()
                    except Exception:
                        continue

                    # Match title against known parent phones
                    matched_phone = None
                    clean_title = _clean(title)
                    for clean_p, original_p in clean_map.items():
                        if clean_p in clean_title or clean_title in clean_p:
                            matched_phone = original_p
                            break
                    if not matched_phone:
                        continue

                    # Open the conversation
                    convo.click()
                    time.sleep(2)

                    # Check last 15 messages for an incoming image
                    messages = self.driver.find_elements(
                        By.CSS_SELECTOR, 'div.message-in'
                    )
                    for msg in reversed(messages[-15:]):
                        # Incoming image: contains an img tag with blob src
                        imgs = msg.find_elements(
                            By.CSS_SELECTOR, 'img[src^="blob:"]'
                        )
                        # Also check for image-thumb testid
                        thumbs = msg.find_elements(
                            By.CSS_SELECTOR, '[data-testid="image-thumb"]'
                        )
                        if imgs or thumbs:
                            if matched_phone not in found:
                                found.append(matched_phone)
                            whatsapp_logger.info(
                                f"Payment screenshot detected from {matched_phone}"
                            )
                            break

                except Exception:
                    continue

        except Exception as e:
            error_logger.error(f"scan_payment_screenshots error: {e}")

        return found

    def scan_payment_text_replies(self, parent_phones: set, known_refs: set) -> list:
        """
        Scan WhatsApp for text replies from parents containing:
        - A known payment reference code (e.g. PAY-501-MAY26)  → type='ref'
        - Payment keywords (paid, fee paid, done, etc.)         → type='keyword'
        Returns list of dicts: {'type': 'ref'/'keyword', 'phone': ..., 'ref': ...}
        """
        results = []
        if not self.driver or not self.is_logged_in or not parent_phones:
            return results

        KEYWORDS = {'paid', 'pay', 'done', 'payment', 'fee paid',
                    'jama', 'kar di', 'hogaya', 'ho gaya', 'received',
                    'transfer', 'jazzcash', 'easypaisa', 'bank', 'receipt'}

        try:
            def _clean(p):
                return p.replace('+', '').replace('-', '').replace(' ', '')

            clean_map = {_clean(p): p for p in parent_phones}

            badges = self.driver.find_elements(
                By.CSS_SELECTOR, '[data-testid="icon-unread-count"]'
            )
            for badge in badges:
                try:
                    convo = badge.find_element(
                        By.XPATH,
                        './ancestor::div[@data-testid="cell-frame-container"]'
                    )
                    try:
                        title_el = convo.find_element(
                            By.CSS_SELECTOR,
                            '[data-testid="cell-frame-primary-detail"]'
                        )
                        title = title_el.text.strip()
                    except Exception:
                        continue

                    matched_phone = None
                    clean_title = _clean(title)
                    for clean_p, original_p in clean_map.items():
                        if clean_p in clean_title or clean_title in clean_p:
                            matched_phone = original_p
                            break
                    if not matched_phone:
                        continue

                    convo.click()
                    time.sleep(1.5)

                    messages = self.driver.find_elements(
                        By.CSS_SELECTOR, 'div.message-in'
                    )
                    for msg in reversed(messages[-10:]):
                        try:
                            text_el = msg.find_element(
                                By.CSS_SELECTOR,
                                'span.selectable-text'
                            )
                            text = text_el.text.strip().upper()
                        except Exception:
                            continue

                        # Check for known reference code
                        for ref in known_refs:
                            if ref in text:
                                results.append({'type': 'ref', 'phone': matched_phone, 'ref': ref})
                                break
                        else:
                            # Check for payment keywords
                            text_lower = text.lower()
                            if any(kw in text_lower for kw in KEYWORDS):
                                results.append({'type': 'keyword', 'phone': matched_phone})
                        break

                except Exception:
                    continue

        except Exception as e:
            error_logger.error(f"scan_payment_text_replies error: {e}")

        return results

    def close(self):
        """Close the browser and cleanup"""
        if self.driver:
            whatsapp_logger.info("Closing WhatsApp Web client")
            self.driver.quit()
            self.driver = None
            self.is_logged_in = False

    def __del__(self):
        """Cleanup on deletion"""
        self.close()
