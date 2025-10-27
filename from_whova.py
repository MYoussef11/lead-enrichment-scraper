import asyncio
import time
import logging
import re
import random
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from playwright.async_api import Page, Locator, Browser, BrowserContext
import logging

# --- Module-level Constants ---

CARD_SELECTOR = ".attendee-profile-main"
MODAL_ANCHORS = [".attendee-profile-primary-info", ".attendee-profile-modal", "[class*='profile-modal']", "[class*='attendee-modal']"]

# Debounce/shared flags
_LAST_CAPTCHA_AT = 0.0
_DETECTED_THIS_PAGE = False

logger = logging.getLogger(__name__)


def _log(message: str):
    """
    Route legacy print statements through logging with level inference.
    """
    normalized = (message or "").lstrip()
    if normalized.startswith("[ERROR]"):
        logger.error(message)
    elif normalized.startswith("[WARNING]"):
        logger.warning(message)
    elif normalized.startswith("[DEBUG]"):
        logger.debug(message)
    else:
        logger.info(message)

# --- Internal Helper Functions ---

def _clean(s: Optional[str]) -> str:
    """Removes extra whitespace and non-breaking spaces from a string."""
    if not s:
        return ""
    return re.sub(r"\s+", " ", s.replace("\u00a0", " ")).strip()


def _split_title_and_company(raw_text: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Attempt to split a combined "Title at Company" string into its components.
    Returns (job_title, company). Either value may be None if parsing fails.
    """
    if not raw_text:
        return None, None

    text = raw_text.strip()
    patterns = [" at ", " @ "]
    for pattern in patterns:
        if pattern in text:
            left, right = text.split(pattern, 1)
            left = left.strip(" ,|-")
            right = right.strip(" ,|-")
            if left and right:
                return left, right

    # Fallback: try comma separation, e.g., "Director, City of X"
    if "," in text:
        left, right = text.split(",", 1)
        left = left.strip(" -|")
        right = right.strip()
        if left and right:
            return left, right

    return None, text

async def _safe_text(loc: Locator) -> str:
    """Safely extracts inner text from a Locator, returning empty on error."""
    try:
        return _clean(await loc.inner_text())
    except Exception:
        return ""

async def _detect_and_wait_for_captcha(page: Page, *, page_scope: str = "global", snapshot_dir: Path = Path("out")) -> bool:
    """
    Heuristically detect a CAPTCHA that prevents interaction.
    Returns True iff we actually paused and you should 'resume' after solving.
    Debounced to avoid repeated pauses; stricter signals to reduce false positives.
    """
    global _LAST_CAPTCHA_AT, _DETECTED_THIS_PAGE

    # --- Debounce quickly if we just paused recently ---
    now = time.time()
    if now - _LAST_CAPTCHA_AT < 45:   # 45s cooldown
        return False

    # --- Fast check: is there a known recaptcha / cloudflare / verify widget? ---
    recaptcha_iframes = page.locator('iframe[title*="recaptcha" i], iframe[src*="recaptcha" i]')
    challenge_text = page.locator(':text("verify you are human"), :text("Not a robot"), :text("security check"), :text("captcha")')

    has_iframe = False
    has_text = False
    try:
        has_iframe = (await recaptcha_iframes.count()) > 0
    except:
        pass
    try:
        has_text = (await challenge_text.count()) > 0
    except:
        pass

    # --- Secondary signal: is interaction *blocked* for a short time? ---
    # Try a harmless click into the page content area and type a noop key; if that fails, it hints a blocking overlay.
    interaction_blocked = False
    try:
        await page.mouse.move(300, 300)
        await page.mouse.click(300, 300, delay=50)
        await page.keyboard.press("Shift", delay=50)
    except:
        interaction_blocked = True

    # Require strong signal: (recaptcha iframe AND challenge text) OR (iframe AND interaction blocked)
    strong_suspect = (has_iframe and has_text) or (has_iframe and interaction_blocked)
    if not strong_suspect:
        return False

    # --- Snapshot once per page (optional but helpful) ---
    if not _DETECTED_THIS_PAGE:
        _DETECTED_THIS_PAGE = True
        ts = int(now)
        snapshot_dir.mkdir(exist_ok=True, parents=True)
        try:
            img = snapshot_dir / f"debug_captcha_{ts}.png"
            html = snapshot_dir / f"debug_captcha_{ts}.html"
            await page.screenshot(path=str(img), full_page=True)
            html_content = await page.content()
            html.write_text(html_content, encoding="utf-8")
            _log(f"[DEBUG] Saved captcha snapshot: {img} / {html}")
        except Exception as e:
            _log(f"[DEBUG] Snapshot failed: {e}")

    _log("\n[CAPTCHA DETECTED] Playwright inspector opened. Solve the CAPTCHA in the browser, then click 'Resume' to continue.")
    try:
        await page.pause()  # you solve manually
    except Exception:
        # If something closes, don't crash the run
        return False

    # After resume, verify the attendee grid is visible again
    try:
        await page.wait_for_selector(CARD_SELECTOR, timeout=15000)
        _log("[INFO] Attendee cards visible after CAPTCHA resume.")
    except Exception:
        _log("[WARNING] Cards not visible after CAPTCHA; continuing anyway.")

    _LAST_CAPTCHA_AT = time.time()
    return True


async def _open_profile(page: Page, card: Locator) -> bool:
    """Attempts to open a profile modal by clicking on a stable target."""
    try:
        await card.scroll_into_view_if_needed()
        await card.hover()
        await page.wait_for_timeout(random.uniform(100, 300))

        view_selectors = [
            'button:has-text("View profile")',
            'button:has-text("View")',
            'a:has-text("View profile")',
            '[class*="view-profile"]',
            '[class*="profile-button"]'
        ]

        for selector in view_selectors:
            view_button = card.locator(selector)
            if await view_button.count() > 0 and await view_button.is_visible():
                try:
                    await view_button.click()
                    return True
                except Exception:
                    break  # Try fallback

        # Fallback to clicking the main card body
        try:
            await card.click()
            return True
        except Exception as click_err:
            # Assume this failure might be due to CAPTCHA
            _log(f"  [WARNING] Failed to open profile: {click_err}")
            _log("  [INFO] Attempting CAPTCHA check due to click failure...")
            paused = await _detect_and_wait_for_captcha(page)
            if paused:
                # Retry after user solves CAPTCHA
                try:
                    await card.scroll_into_view_if_needed()
                    await card.click()
                    return True
                except Exception:
                    return False
            return False
    except Exception as e:
        _log(f"  [WARNING] Failed to open profile: {e}")
        return False


async def _wait_for_modal(page: Page, timeout: int = 10000) -> bool:
    """Waits for one of the known modal selectors to become visible."""
    for sel in MODAL_ANCHORS:
        try:
            await page.wait_for_selector(sel, state="visible", timeout=timeout)
            return True
        except Exception:
            continue
    
    # Additional fallback: wait for any modal-like element
    modal_selectors = [
        '[role="dialog"]',
        '[class*="modal"]',
        '.modal',
        '.popup'
    ]
    for sel in modal_selectors:
        try:
            await page.wait_for_selector(sel, state="visible", timeout=2000)
            return True
        except Exception:
            continue
    
    return False

async def _close_any_overlay(page: Page) -> bool:
    """Closes any overlay with multiple aggressive strategies."""
    _log("    Attempting to close modal...")
    
    # Strategy 1: Try multiple close button selectors
    close_selectors = [
        'button[aria-label="Close"]',
        '[data-testid="modal-close"]',
        '.close',
        '[class*="close"]',
        'button:has-text("Close")',
        'button:has-text("×")',
        'button:has-text("X")',
        '[class*="modal-close"]'
    ]
    
    for selector in close_selectors:
        try:
            close_buttons = page.locator(selector)
            count = await close_buttons.count()
            for i in range(count):
                close_button = close_buttons.nth(i)
                if await close_button.is_visible():
                    await close_button.scroll_into_view_if_needed()
                    await close_button.click()
                    await page.wait_for_timeout(1000)
                    _log(f"    Closed with selector: {selector}")
                    return True
        except Exception:
            continue
    
    # Strategy 2: Click on backdrop/overlay areas
    try:
        # Try clicking at different positions that might be the backdrop
        backdrop_positions = [
            (50, 50),    # top-left
            (100, 100),  # slightly offset
            (200, 100),  # right side
            (100, 200)   # bottom
        ]
        for x, y in backdrop_positions:
            await page.mouse.click(x, y)
            await page.wait_for_timeout(500)
        _log("    Closed by clicking backdrop")
        return True
    except:
        pass
    
    # Strategy 3: Multiple Escape presses
    try:
        for _ in range(3):
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(500)
        _log("    Closed with Escape key")
        return True
    except:
        pass
    
    # Strategy 4: Try browser back
    try:
        await page.go_back()
        await page.wait_for_timeout(1000)
        _log("    Closed with back navigation")
        return True
    except:
        pass
    
    _log("    [WARNING] Could not close modal automatically")
    return False

async def _scrape_modal_data(page: Page) -> Dict[str, Any]:
    """Scrapes the detailed information from an open profile modal."""
    # More flexible selectors for name and affiliation
    name_selectors = [
        '[id$="-attendee-profile-name"]',
        '[class*="profile-name"]',
        'h1',
        'h2',
        'h3'
    ]
    
    aff_selectors = [
        '[id$="-attendee-profile-aff"]',
        '[class*="affiliation"]',
        '[class*="company"]',
        '[class*="organization"]'
    ]

    title_selectors = [
        '[class*="profile-title"]',
        '[class*="job-title"]',
        '[class*="title"]',
        '[class*="position"]',
        '[id*="profile-title"]',
        '.attendee-profile-title'
    ]
    
    name = ""
    affiliation = ""
    job_title = ""
    
    for selector in name_selectors:
        name_loc = page.locator(selector).first
        if await name_loc.count() > 0:
            name = await _safe_text(name_loc)
            if name:
                break
    
    for selector in aff_selectors:
        aff_loc = page.locator(selector).first
        if await aff_loc.count() > 0:
            affiliation = await _safe_text(aff_loc)
            if affiliation:
                break

    for selector in title_selectors:
        title_loc = page.locator(selector).first
        if await title_loc.count() > 0:
            candidate = await _safe_text(title_loc)
            candidate_lower = candidate.lower()
            if candidate and candidate_lower not in {name.lower(), affiliation.lower()}:
                job_title = candidate
                break
    
    name = name.strip()
    if name.lower() in {"attendees", "attendee"}:
        name = ""

    affiliation_clean = affiliation.strip()

    # If we didn't find a dedicated title, try to parse it from the affiliation string.
    parsed_title, parsed_company = _split_title_and_company(affiliation_clean)
    if not job_title and parsed_title:
        job_title = parsed_title
        affiliation_clean = parsed_company or affiliation_clean
    elif job_title and parsed_company and affiliation_clean and affiliation_clean.lower().startswith(job_title.lower()):
        # Some selectors may return combined "Title at Company". Try to split.
        job_split, company_split = _split_title_and_company(job_title)
        if job_split and company_split:
            job_title = job_split
            affiliation_clean = company_split

    return {
        "name": name,
        "affiliation": affiliation_clean,
        "job_title": job_title.strip() if job_title else "",
    }


async def _scrape_cards_on_page(page: Page) -> List[Dict[str, Any]]:
    """Iterates through and scrapes all profile cards on the current page."""
    results = []
    processed_names = set()
    
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=10000)
        await page.wait_for_timeout(2000)
    except Exception:
        pass
    
    cards = page.locator(CARD_SELECTOR)
    count = await cards.count()
    _log(f"[INFO] Found {count} attendee cards on this page.")

    for i in range(count):
        if page.is_closed():
            _log("  [ERROR] Page appears to be closed. Aborting page scraping to avoid exceptions.")
            break
        card = cards.nth(i)
        try:
            _log(f"  Processing card {i+1}/{count}...")
            
            if not await _open_profile(page, card):
                _log(f"  [WARNING] Could not open profile for card {i+1}")
                continue
            
            # Wait for modal with longer timeout
            if not await _wait_for_modal(page, timeout=10000):
                _log(f"  [WARNING] Modal did not appear for card {i+1}")
                await _close_any_overlay(page)
                continue

            data = await _scrape_modal_data(page)
            name = (data.get("name") or "").strip()
            if name:
                if name in processed_names:
                    _log(f"  [INFO] Skipping duplicate name on this page: {name}")
                else:
                    processed_names.add(name)
                    results.append(data)
                    _log(f"  ✓ Scraped: {name}")
            else:
                _log(f"  ⚠ No data extracted from card {i+1}")
            
            # Close the modal and verify it's closed
            close_success = await _close_any_overlay(page)
            if not close_success:
                _log(f"  [WARNING] Modal might not have closed properly for card {i+1}")

            await _detect_and_wait_for_captcha(page)
            
            # Wait for modal to disappear
            try:
                await page.wait_for_selector(CARD_SELECTOR, state="visible", timeout=5000)
            except:
                pass
            
            # Wait before next card
            await page.wait_for_timeout(random.uniform(1000, 2000))

        except Exception as e:
            msg = str(e)
            _log(f"  [ERROR] Failed to scrape profile card {i+1}/{count}. Error: {e}")
            # If the page was closed or context lost, bail the page loop so main can close/recreate context
            if "Target page, context or browser has been closed" in msg or page.is_closed():
                _log("  [ERROR] Page/context closed — stopping processing of this attendee page.")
                break
            try:
                await _close_any_overlay(page)
            except:
                pass
            continue
    
    return results

async def _click_next_page(page: Page) -> bool:
    """Click the next page control reliably on Whova."""
    _log("  Looking for next page button...")

    # Always scroll to bottom so pagination is in view
    try:
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(500)
    except Exception:
        pass

    # Ensure cards exist and capture first-card text to detect change
    try:
        await page.wait_for_selector(CARD_SELECTOR, state="visible", timeout=8000)
    except Exception:
        _log("  [INFO] Attendee cards not visible before pagination click.")
    try:
        prev_first_card = (await page.locator(CARD_SELECTOR).first.inner_text()).strip()
    except Exception:
        prev_first_card = ""

    # Capture current page number if present
    def _int_or_none(s: str):
        s = (s or "").strip()
        return int(s) if s.isdigit() else None

    prev_page_num = None
    try:
        ind = page.locator('[aria-current="page"], .pagination .active, .pagination li.active, [aria-label*="current page"]')
        if await ind.count() > 0:
            txt = await ind.first.text_content()
            prev_page_num = _int_or_none(txt)
    except Exception:
        pass

    before_url = page.url if hasattr(page, "url") else ""

    # List pagination labels for debug
    try:
        pag_items = page.locator('.pagination a, .pagination button, nav[aria-label*="pagination"] a, nav[aria-label*="pagination"] button')
        labels = []
        for i in range(await pag_items.count()):
            t = (await pag_items.nth(i).text_content() or "").strip()
            if t:
                labels.append(t)
        if labels:
            _log(f"  [DEBUG] Pagination labels: {labels}")
    except Exception:
        pass

    # Strategy A: click chevron ">" or element with aria-label next
    chevron_selectors = [
        'a[aria-label*="Next" i]',
        'button[aria-label*="Next" i]',
        'a:has-text(">")',
        'button:has-text(">")',
        '[rel="next"]'
    ]
    for sel in chevron_selectors:
        try:
            el = page.locator(sel).first
            if await el.count() == 0:
                continue
            await el.scroll_into_view_if_needed()
            try:
                if await el.is_disabled():
                    _log("  [INFO] Next is disabled — likely last page.")
                    return False
            except Exception:
                pass
            await el.click(timeout=3000)
            moved = await _verify_moved(page, before_url, prev_first_card, prev_page_num)
            if moved:
                _log("  [INFO] Successfully navigated using chevron/Next control.")
                return True
        except Exception as e:
            _log(f"  [DEBUG] Chevron selector {sel} failed: {e}")
            continue

    # Strategy B: click numeric (current+1)
    # Find numeric items and the one that equals prev_page_num+1 (or 2 if current unknown and '1' visible)
    try:
        nums = []
        pag_nums = page.locator('.pagination a, .pagination button, nav[aria-label*="pagination"] a, nav[aria-label*="pagination"] button')
        count = await pag_nums.count()
        for i in range(count):
            node = pag_nums.nth(i)
            txt = (await node.text_content() or "").strip()
            n = _int_or_none(txt)
            if n is not None:
                nums.append((n, node))
        if nums:
            target_num = None
            if prev_page_num is not None:
                target_num = prev_page_num + 1
            else:
                # Heuristic: if we see "1" in pager, click "2"
                if any(n == 1 for n, _ in nums):
                    target_num = 2
            if target_num is not None:
                cand = [node for (n, node) in nums if n == target_num]
                if cand:
                    el = cand[0]
                    await el.scroll_into_view_if_needed()
                    await el.click(timeout=3000)
                    moved = await _verify_moved(page, before_url, prev_first_card, prev_page_num)
                    if moved:
                        _log(f"  [INFO] Successfully navigated to page {target_num} via numeric pager.")
                        return True
    except Exception as e:
        _log(f"  [DEBUG] Numeric pagination failed: {e}")

    _log("  [INFO] Next page click did not navigate. Treating as end or transient error.")
    return False


async def _verify_moved(page: Page, before_url: str, prev_first_card: str, prev_page_num: Optional[int]) -> bool:
    """Wait up to ~10s to verify navigation via URL, first-card text, or page number change."""
    for _ in range(20):
        await page.wait_for_timeout(500)
        # URL
        try:
            if before_url and page.url and page.url != before_url:
                return True
        except Exception:
            pass
        # First card text
        try:
            cards_now = page.locator(CARD_SELECTOR)
            if await cards_now.count() > 0:
                now_txt = (await cards_now.first.inner_text()).strip()
                if prev_first_card and now_txt and now_txt != prev_first_card:
                    return True
        except Exception:
            pass
        # Page number
        try:
            ind_now = page.locator('[aria-current="page"], .pagination .active, .pagination li.active, [aria-label*="current page"]')
            if await ind_now.count() > 0:
                txt_now = await ind_now.first.text_content()
                now_num = int(txt_now.strip()) if txt_now and txt_now.strip().isdigit() else None
                if prev_page_num is not None and now_num is not None and now_num != prev_page_num:
                    return True
        except Exception:
            pass
    # one last stabilization attempt: cards visible?
    try:
        await page.wait_for_selector(CARD_SELECTOR, state="visible", timeout=3000)
    except Exception:
        pass
    return False

# --- Public API Functions ---

async def authenticate_whova(browser: Browser, event_url: str, storage_state_path: Path) -> BrowserContext:
    """
    Handles the authentication flow for Whova, saving the session state.
    """
    storage_state_path = Path(storage_state_path)
    context = await browser.new_context()
    page = await context.new_page()
    
    try:
        await page.goto(event_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)

        logged_in = await verify_whova_login(page)

        if not logged_in:
            _log("\n[INFO] Whova authentication required.")
            _log("Please log in manually in the browser window that opened.")
            await asyncio.to_thread(input, "\nPress Enter here once you have finished logging in: ")
            await page.goto(event_url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(3000)
            logged_in = await verify_whova_login(page)

        if logged_in:
            storage_state_path.parent.mkdir(parents=True, exist_ok=True)
            await context.storage_state(path=str(storage_state_path))
            _log(f"[SUCCESS] Whova session state saved to: {storage_state_path}")
        else:
            _log("[WARNING] Login may not have been successful. Please check the browser.")

        await page.close()
        return context
        
    except Exception as e:
        await page.close()
        raise RuntimeError(f"Authentication failed: {e}")


async def verify_whova_login(page: Page) -> bool:
    """
    Confirms that Whova attendee cards are accessible, indicating an authenticated session.
    """
    try:
        await page.wait_for_selector(CARD_SELECTOR, timeout=5000)
        return await page.locator(CARD_SELECTOR).count() > 0
    except Exception:
        return False

async def scrape_whova_attendees(page: Page, event_url: str) -> List[Dict[str, Any]]:
    """Scrapes all attendee data from a Whova event using a provided page."""
    try:
        await page.goto(event_url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_selector(CARD_SELECTOR, timeout=30000)
    except Exception as e:
        raise RuntimeError(f"Failed to load Whova event page: {e}")

    all_profiles: List[Dict[str, Any]] = []
    seen_profiles = set()  # To avoid duplicates across pages (name, affiliation)
    page_idx = 1
    max_pages = 100  # Safety limit

    while page_idx <= max_pages:

        global _DETECTED_THIS_PAGE
        _DETECTED_THIS_PAGE = False

        _log(f"\n--- Processing Whova Attendee Page {page_idx} ---")

        try:
            # Scrape all cards on this page
            page_profiles = await _scrape_cards_on_page(page)

            # Deduplicate across pages
            added_this_page = 0
            for p in page_profiles:
                name = (p.get("name") or "").strip()
                aff = (p.get("affiliation") or "").strip()
                key = (name, aff)
                if not name:
                    continue
                if key in seen_profiles:
                    _log(f"  [INFO] Skipping duplicate across pages: {key}")
                    continue
                seen_profiles.add(key)
                all_profiles.append(p)
                added_this_page += 1

            _log(f"Scraped {len(page_profiles)} profiles from this page. Added {added_this_page}. Total so far: {len(all_profiles)}")
            
            # Check for CAPTCHA and handle if detected
            await _detect_and_wait_for_captcha(page)

            # Attempt to navigate to next page
            moved = await _click_next_page(page)
            if not moved:
                _log("\n[INFO] No more pages found. Whova scraping complete.")
                break

            # navigation succeeded: increment page index and allow small stabilization wait
            page_idx += 1
            await page.wait_for_timeout(random.uniform(1.0, 2.5))

            # ensure attendee cards present for the next iteration (best-effort)
            try:
                await page.wait_for_selector(CARD_SELECTOR, timeout=10000, state="visible")
            except Exception:
                try:
                    await page.reload(timeout=15000)
                    await page.wait_for_selector(CARD_SELECTOR, timeout=10000, state="visible")
                except Exception as e:
                    _log(f"  [WARNING] After navigation, attendee cards did not appear: {e}")
                    break

        except Exception as e:
            msg = str(e)
            _log(f"[ERROR] Error processing page {page_idx}: {e}")
            if "Target page, context or browser has been closed" in msg or getattr(page, "is_closed", lambda: False)():
                _log("  [ERROR] Page/context closed — aborting Whova scraping loop.")
                break
            break

    try:
        await page.close()
    except Exception:
        pass

    return all_profiles
