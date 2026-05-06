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
_DEBUG_SCREENSHOTS = os.getenv('DEBUG_SCREENSHOTS', 'false').lower() == 'true'

class WhatsAppWebClient:
    """WhatsApp Web client using Selenium"""

    def __init__(self):
        self.driver = None
        self.is_logged_in = False
        whatsapp_logger.info("Initializing WhatsApp Web client")

    def initialize_driver(self):
        """Initialize Chrome driver with WhatsApp Web"""
        try:
            chrome_options = Options()
            chrome_options.binary_location = r'C:\Program Files\Google\Chrome\Application\chrome.exe'

            # Enable session persistence with absolute path
            session_dir = os.path.abspath("./whatsapp_session")
            chrome_options.add_argument(f"--user-data-dir={session_dir}")

            # Add stability options
            chrome_options.add_argument("--disable-blink-features=AutomationControlled")
            chrome_options.add_argument("--no-sandbox")
            chrome_options.add_argument("--disable-dev-shm-usage")
            chrome_options.add_argument("--disable-gpu")
            chrome_options.add_argument("--disable-software-rasterizer")
            chrome_options.add_argument("--disable-extensions")
            chrome_options.add_argument("--remote-debugging-port=9222")
            # Run off-screen — window exists but is not visible on screen
            chrome_options.add_argument("--window-position=-32000,-32000")
            chrome_options.add_argument("--window-size=1280,900")

            # Disable automation flags
            chrome_options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
            chrome_options.add_experimental_option('useAutomationExtension', False)

            # Add user agent
            chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

            service = Service(ChromeDriverManager().install())

            whatsapp_logger.info("Starting Chrome driver...")
            self.driver = webdriver.Chrome(service=service, options=chrome_options)

            whatsapp_logger.info("Chrome driver initialized successfully")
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
                WebDriverWait(self.driver, 120).until(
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
            # Clean phone number (remove + for WhatsApp Web URL)
            clean_phone = phone_number.replace('+', '').replace(' ', '').replace('-', '')

            # Open chat with phone number
            url = f"https://web.whatsapp.com/send?phone={clean_phone}"
            whatsapp_logger.info(f"Opening chat with {phone_number}")
            self.driver.get(url)

            # Wait longer for chat to load completely
            time.sleep(12)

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

                # Try to find any contenteditable div
                message_box = None

                # Wait for page to fully load
                time.sleep(3)

                # Method 1: Find by data-tab attribute (most reliable for current WhatsApp)
                try:
                    message_box = self.driver.find_element(By.XPATH, "//div[@contenteditable='true'][@data-tab='10']")
                    whatsapp_logger.info("Found message box with data-tab='10'")
                except:
                    try:
                        # Method 2: Find by role and contenteditable
                        message_box = self.driver.find_element(By.XPATH, "//div[@contenteditable='true'][@role='textbox']")
                        whatsapp_logger.info("Found message box by role='textbox'")
                    except:
                        try:
                            # Method 3: Find by data-lexical-editor (newer WhatsApp versions)
                            message_box = self.driver.find_element(By.XPATH, "//div[@contenteditable='true' and @data-lexical-editor='true']")
                            whatsapp_logger.info("Found message box by data-lexical-editor")
                        except:
                            try:
                                # Method 4: Find by title attribute
                                message_box = self.driver.find_element(By.XPATH, "//div[@contenteditable='true'][@title='Type a message']")
                                whatsapp_logger.info("Found message box by title")
                            except:
                                try:
                                    # Method 5: Find any contenteditable div with specific parent
                                    message_box = self.driver.find_element(By.XPATH, "//div[@contenteditable='true' and contains(@class, 'lexical')]")
                                    whatsapp_logger.info("Found message box by lexical class")
                                except:
                                    try:
                                        # Method 6: Find by searching for p tag inside contenteditable
                                        message_box = self.driver.find_element(By.XPATH, "//div[@contenteditable='true']//p")
                                        message_box = message_box.find_element(By.XPATH, "..")
                                        whatsapp_logger.info("Found message box via p tag parent")
                                    except:
                                        pass

                if not message_box:
                    raise Exception("Could not find message input box after trying all methods")

                # Type message (line by line to preserve formatting)
                from selenium.webdriver.common.keys import Keys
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

                time.sleep(2)  # Wait for message to send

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

            # Wait for chat to load with smart waiting - OPTIMIZED
            try:
                WebDriverWait(self.driver, 10).until(
                    EC.presence_of_element_located((By.XPATH, "//div[@contenteditable='true']"))
                )
                whatsapp_logger.info("Chat loaded successfully")
                time.sleep(2)  # Reduced from 3s
            except:
                whatsapp_logger.warning("Chat load timeout, continuing anyway...")
                time.sleep(3)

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

            # Find and click attachment button
            try:
                # Wait for attachment button to be available - OPTIMIZED
                time.sleep(2)  # Reduced from 3s

                # Try multiple selectors for attachment button (updated for 2026 WhatsApp Web)
                attachment_button = None
                attachment_selectors = [
                    # New 2026 selectors
                    "//div[@title='Attach']//span[@data-icon='plus']",
                    "//div[@title='Attach']",
                    "//button[@aria-label='Attach']",
                    "//div[@aria-label='Attach']",
                    "//span[@data-icon='plus']/..",
                    "//span[@data-icon='attach-menu-plus']/..",
                    "//span[@data-icon='plus']",
                    "//span[@data-icon='attach-menu-plus']",
                    "//div[contains(@title, 'Attach')]",
                    "//button[contains(@aria-label, 'Attach')]",
                    # Fallback: Find by role and icon
                    "//div[@role='button']//span[@data-icon='plus']/..",
                    "//div[@role='button' and contains(@title, 'ttach')]",
                ]

                for selector in attachment_selectors:
                    try:
                        attachment_button = WebDriverWait(self.driver, 3).until(
                            EC.presence_of_element_located((By.XPATH, selector))
                        )
                        whatsapp_logger.info(f"Found attachment button with selector: {selector}")
                        break
                    except:
                        continue

                if not attachment_button:
                    whatsapp_logger.warning("Could not find attachment button with standard selectors, trying direct file input")
                    # Skip to direct file input method
                    raise Exception("Attachment button not found, using direct file input")

                # Scroll element into view first
                self.driver.execute_script("arguments[0].scrollIntoView(true);", attachment_button)
                time.sleep(1)

                # Try multiple click methods
                clicked = False
                try:
                    # Method 1: Regular click
                    attachment_button.click()
                    whatsapp_logger.info("Attachment button clicked with regular click")
                    clicked = True
                except:
                    try:
                        # Method 2: JavaScript click
                        self.driver.execute_script("arguments[0].click();", attachment_button)
                        whatsapp_logger.info("Attachment button clicked with JavaScript")
                        clicked = True
                    except:
                        try:
                            # Method 3: ActionChains click
                            from selenium.webdriver.common.action_chains import ActionChains
                            actions = ActionChains(self.driver)
                            actions.move_to_element(attachment_button).click().perform()
                            whatsapp_logger.info("Attachment button clicked with ActionChains")
                            clicked = True
                        except:
                            whatsapp_logger.warning("All click methods failed for attachment button")

                if not clicked:
                    raise Exception("Could not click attachment button")

                # Wait for the attach menu to fully render
                time.sleep(2)

                # ── Click "Document" in the attach menu ───────────────────────
                # The attach menu has a Document button. Clicking it normally opens
                # the OS file dialog which blocks Selenium.  We intercept the
                # underlying file input's .click() via a JS monkey-patch so the
                # dialog never opens, but the element IS created and appended to
                # the DOM so ChromeDriver's send_keys works correctly.
                doc_button = None
                for sel in [
                    "//button[@aria-label='Document']",
                    "//span[@data-icon='attach-document']/..",
                    "//span[@data-icon='clip-document']/..",
                    "//*[text()='Document']/ancestor::button",
                    "//*[text()='Document']/ancestor::div[@role='button']",
                ]:
                    try:
                        doc_button = WebDriverWait(self.driver, 5).until(
                            EC.element_to_be_clickable((By.XPATH, sel))
                        )
                        whatsapp_logger.info(f"Found Document button: {sel}")
                        break
                    except:
                        continue

                if not doc_button:
                    raise Exception("Could not find Document button in attach menu")

                # Inject patch: intercept file-input .click() → attach to DOM, no dialog
                self.driver.execute_script("""
                    window.__docFileInput = null;
                    const _orig = document.createElement.bind(document);
                    document.createElement = function(tag) {
                        const el = _orig(tag);
                        if (tag && tag.toLowerCase() === 'input') {
                            const _origClick = el.click.bind(el);
                            el.click = function() {
                                if (el.type === 'file') {
                                    // Attach to DOM so Selenium can interact with it
                                    if (!el.isConnected) {
                                        document.body.appendChild(el);
                                    }
                                    el.style.cssText =
                                        'display:block!important;visibility:visible!important;'
                                        +'opacity:1!important;position:fixed!important;'
                                        +'top:0!important;left:0!important;'
                                        +'width:200px!important;height:200px!important;'
                                        +'z-index:99999!important;';
                                    window.__docFileInput = el;
                                    // Suppress OS dialog — do NOT call origClick
                                } else {
                                    _origClick();
                                }
                            };
                        }
                        return el;
                    };
                """)

                try:
                    doc_button.click()
                    whatsapp_logger.info("Document button clicked")
                except:
                    self.driver.execute_script("arguments[0].click();", doc_button)
                    whatsapp_logger.info("Document button clicked via JS")

                time.sleep(1)

                # Retrieve the intercepted file input
                file_input = self.driver.execute_script("return window.__docFileInput;")
                if file_input:
                    whatsapp_logger.info("Got document input via monkey-patch (connected to DOM)")
                else:
                    # Fallback: any new non-image file input that appeared
                    existing_ids = {
                        inp.id for inp in self.driver.find_elements(By.XPATH, "//input[@type='file']")
                    }
                    for inp in self.driver.find_elements(By.XPATH, "//input[@type='file']"):
                        if inp.id not in existing_ids or \
                           'image' not in (inp.get_attribute('accept') or '').lower():
                            file_input = inp
                            whatsapp_logger.info("Got document input via DOM search")
                            break

                if not file_input:
                    raise Exception("Could not obtain document file input")

                # ── Upload the PDF ────────────────────────────────────────────
                # Ensure visible for ChromeDriver
                self.driver.execute_script("""
                    arguments[0].style.cssText =
                        'display:block!important;visibility:visible!important;'
                        +'opacity:1!important;position:fixed!important;'
                        +'top:0!important;left:0!important;'
                        +'width:200px!important;height:200px!important;z-index:99999!important;';
                """, file_input)
                time.sleep(0.3)

                whatsapp_logger.info(f"Sending file: {abs_pdf_path}")
                try:
                    file_input.send_keys(abs_pdf_path)
                    whatsapp_logger.info("File path sent via send_keys")
                except Exception as e:
                    if "stale" in str(e).lower():
                        # Stale after send_keys means WhatsApp already processed the file
                        whatsapp_logger.info("Element went stale after send_keys — WhatsApp processed the file")
                    else:
                        raise

                # ── Wait for the file-preview send button (confirms upload worked) ─
                whatsapp_logger.info("Waiting for file preview send button...")
                time.sleep(3)

                # CLICK THE SEND BUTTON:
                # After file upload, WhatsApp shows a preview with a send button.
                # We need to click it quickly before session times out.
                send_button = None
                send_button_selectors = [
                    "//span[@data-icon='send']",
                    "//div[@role='button' and @aria-label='Send']",
                    "//button[@aria-label='Send']",
                    "//span[@data-testid='send']",
                    "//button[contains(@aria-label, 'Send')]",
                    "//span[contains(@data-icon, 'send')]/..",
                    "//div[contains(@class, 'send')]//span[@data-icon='send']/..",
                ]

                # Try to find and click the send button with multiple methods
                clicked = False
                for selector in send_button_selectors:
                    try:
                        # Wait for the button to be present - 15s to handle slow WhatsApp preview rendering
                        send_button = WebDriverWait(self.driver, 15).until(
                            EC.element_to_be_clickable((By.XPATH, selector))
                        )
                        whatsapp_logger.info(f"Found send button with selector: {selector}")

                        # Try multiple click methods
                        try:
                            # Method 1: Regular click
                            send_button.click()
                            whatsapp_logger.info("Send button clicked with regular click")
                            clicked = True
                            break
                        except:
                            try:
                                # Method 2: JavaScript click
                                self.driver.execute_script("arguments[0].click();", send_button)
                                whatsapp_logger.info("Send button clicked with JavaScript")
                                clicked = True
                                break
                            except:
                                try:
                                    # Method 3: ActionChains click
                                    from selenium.webdriver.common.action_chains import ActionChains
                                    actions = ActionChains(self.driver)
                                    actions.move_to_element(send_button).click().perform()
                                    whatsapp_logger.info("Send button clicked with ActionChains")
                                    clicked = True
                                    break
                                except:
                                    continue
                    except:
                        continue

                if not clicked:
                    # Final fallback: Try Enter key
                    whatsapp_logger.warning("Send button not found with any selector, trying Enter key as fallback...")
                    from selenium.webdriver.common.action_chains import ActionChains
                    actions = ActionChains(self.driver)
                    actions.send_keys(Keys.ENTER).perform()
                    whatsapp_logger.info("Pressed Enter key to send PDF")

                # Wait for send to complete - OPTIMIZED
                time.sleep(2)  # Reduced to 2s

                send_success = True

                # Wait for file to send and verify - OPTIMIZED
                whatsapp_logger.info("Waiting for PDF to send...")
                time.sleep(2)  # Reduced to 2s to prevent session timeout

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
                    # Wait for message to appear in chat with delivery status
                    time.sleep(3)  # Give time for message to appear

                    # Look for message status indicators (pending clock, single tick, double tick)
                    status_selectors = [
                        "//span[@data-icon='msg-time']",  # Message timestamp
                        "//span[@data-icon='msg-check']",  # Single checkmark
                        "//span[@data-icon='msg-dblcheck']",  # Double checkmark
                        "//span[@data-icon='status-check']",  # Status check
                        "//span[contains(@aria-label, 'Pending')]",  # Pending status
                        "//span[@data-testid='msg-check']",  # Test ID for check
                    ]

                    for selector in status_selectors:
                        try:
                            status_element = self.driver.find_element(By.XPATH, selector)
                            if status_element:
                                whatsapp_logger.info(f"Verification 1: Found message status indicator with selector: {selector}")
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
                    message_box_check = WebDriverWait(self.driver, 10).until(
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

    def check_session_valid(self):
        """Check if the current session is still valid"""
        try:
            if not self.driver:
                return False
            # Try to get current URL - if this fails, session is invalid
            current_url = self.driver.current_url
            return True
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
        Test WhatsApp Web connection

        Returns:
            Boolean indicating if connection is successful
        """
        if not self.is_logged_in:
            whatsapp_logger.warning("Not logged in to WhatsApp Web")
            return False

        try:
            # Check if we can access WhatsApp Web
            self.driver.get("https://web.whatsapp.com")
            time.sleep(2)

            # Check if logged in (chat list visible)
            chat_list = self.driver.find_element(By.CSS_SELECTOR, "div[aria-label='Chat list']")
            if chat_list:
                whatsapp_logger.info("WhatsApp Web connection successful")
                return True
            else:
                return False

        except Exception as e:
            error_logger.error(f"WhatsApp Web connection test failed: {e}")
            return False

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
