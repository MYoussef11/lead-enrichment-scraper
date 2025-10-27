import asyncio
import random
import time
import logging
from pathlib import Path
from typing import Dict, Any, Optional
from playwright.async_api import Page
import logging


LOGIN_INDICATORS = [
    'input[placeholder*="Search"]',
    '[data-test-global-nav-link="My Network"]',
    '.feed-identity-module',
    'text="Start a post"'
]

logger = logging.getLogger(__name__)


def _log(message: str):
    normalized = (message or "").lstrip()
    if normalized.startswith("[ERROR]"):
        logger.error(message)
    elif normalized.startswith("[WARNING]") or normalized.startswith("⚠"):
        logger.warning(message)
    elif normalized.startswith("[DEBUG]"):
        logger.debug(message)
    else:
        logger.info(message)


async def authenticate_linkedin(browser, storage_state_path):
    """
    Handles the authentication flow for LinkedIn, saving the session state.
    """
    storage_state_path = Path(storage_state_path)
    context = await browser.new_context()
    page = await context.new_page()
    
    await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
    
    _log("\n[INFO] LinkedIn authentication required.")
    _log("Please log in manually in the browser window that opened.")
    _log("After logging in, return to this terminal and press Enter to continue.")
    
    await asyncio.to_thread(input, "\nPress Enter here once you have finished logging in: ")
    
    # Verify login was successful by checking multiple indicators
    await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
    await page.wait_for_timeout(3000)
    
    logged_in = await verify_linkedin_login(page)
    
    if logged_in:
        storage_state_path.parent.mkdir(parents=True, exist_ok=True)
        await context.storage_state(path=str(storage_state_path))
        _log(f"[SUCCESS] LinkedIn session state saved to: {storage_state_path}")
    else:
        _log("[WARNING] Login may not have been successful. Please check the browser.")
    
    await context.close()


async def verify_linkedin_login(page: Page) -> bool:
    """
    Return True if the current page appears to be authenticated for LinkedIn.
    """
    try:
        if await _check_logged_out(page):
            return False
        
        for indicator in LOGIN_INDICATORS:
            locator = page.locator(indicator).first
            if await locator.count() > 0:
                return True
    except Exception:
        return False
    
    return False


async def find_and_scrape_linkedin_profile(
    page: Page, 
    name: str, 
    company: str = ""
) -> Optional[Dict[str, Any]]:
    """
    Uses LinkedIn's internal search to find and scrape profile data.
    This requires an authenticated LinkedIn session.
    """
    try:
        _log(f"    Searching LinkedIn for: {name}")
        
        # First, check if we're still logged in
        if await _check_logged_out(page):
            _log("    [ERROR] Not logged into LinkedIn. Session may have expired.")
            return None
        
        # Try to stay on the same page to avoid navigation issues
        current_url = page.url
        
        # If we're not on a LinkedIn page, go to feed
        if "linkedin.com" not in current_url:
            await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
            await page.wait_for_timeout(2000)
        
        # Find the search input with multiple selector strategies
        search_input = None
        search_selectors = [
            'input[placeholder*="Search"]',
            'input[role*="combobox"]',
            '.search-global-typeahead__input',
            'input[type*="text"]'
        ]
        
        for selector in search_selectors:
            search_input = page.locator(selector).first
            if await search_input.count() > 0 and await search_input.is_visible():
                break
            else:
                search_input = None
        
        if not search_input:
            _log("    [ERROR] Could not find LinkedIn search input - may be logged out")
            # Try to recover by going to feed
            await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)
            return None
        
        # Clear search field carefully
        await search_input.click()
        await page.wait_for_timeout(1000)
        await search_input.press("Control+A")
        await page.wait_for_timeout(500)
        await search_input.press("Backspace")
        await page.wait_for_timeout(500)
        
        # Type search query with human-like delays
        search_query = f"{name}"
        if company:
            search_query += f" {company}"
            
        for char in search_query:
            await search_input.type(char, delay=random.uniform(50, 150))
        
        await page.wait_for_timeout(1000)
        await search_input.press("Enter")
        
        # Wait for search results with multiple strategies
        await page.wait_for_timeout(3000)
        
        # Look for people filter to ensure we're searching people
        people_filters = [
            'button[aria-label*="People"]',
            'button:has-text("People")',
            '[data-test-facet*="people"]'
        ]
        
        for filter_selector in people_filters:
            people_filter = page.locator(filter_selector).first
            if await people_filter.count() > 0 and await people_filter.is_visible():
                # If not active, click it
                if not await people_filter.get_attribute("aria-pressed"):
                    await people_filter.click()
                    await page.wait_for_timeout(2000)
                break
        
        # Wait for results to load
        await page.wait_for_timeout(3000)
        
        # Look for search results with multiple selectors
        result_selectors = [
            '.search-results-container',
            '.reusable-search__entity-result-list',
            '.search-nec__hero',
            '[data-test-id="search-results"]',
            '.search-results__list'
        ]
        
        results_container = None
        for selector in result_selectors:
            results_container = page.locator(selector).first
            if await results_container.count() > 0:
                break
            else:
                results_container = None
        
        if not results_container:
            # Try alternative result detection
            result_items = page.locator('.entity-result, [data-test-result]')
            if await result_items.count() == 0:
                _log(f"    [INFO] No search results found for {name}")
                return None
            else:
                # Use the first result item as our target
                first_result = result_items.first
                profile_link = await _extract_profile_link(first_result, name)
                if profile_link:
                    return await _navigate_and_scrape_profile(page, profile_link, name)
                else:
                    _log(f"    [INFO] No profile link found in results for {name}")
                    return None
        
        # Get the first few results to find the best match
        result_items = results_container.locator('li, .entity-result, [data-test-result]')
        result_count = await result_items.count()
        
        if result_count == 0:
            _log(f"    [INFO] No search results found for {name}")
            return None
        
        # Try first 3 results to find a good match
        for i in range(min(3, result_count)):
            result_item = result_items.nth(i)
            profile_link = await _extract_profile_link(result_item, name)
            if profile_link:
                profile_data = await _navigate_and_scrape_profile(page, profile_link, name)
                if profile_data:
                    return profile_data
        
        _log(f"    [INFO] No suitable LinkedIn profile found for {name}")
        return None
        
    except Exception as e:
        _log(f"    [ERROR] LinkedIn search failed for {name}: {str(e)}")
        return None

async def _check_logged_out(page: Page) -> bool:
    """Check if we've been logged out of LinkedIn."""
    try:
        # Check for login page indicators
        logout_indicators = [
            'input[type="password"]',
            'text="Sign in"',
            'text="Log in"',
            '.login-form'
        ]
        
        for indicator in logout_indicators:
            if await page.locator(indicator).count() > 0:
                return True
        
        # Check if we're on a login-related page
        current_url = page.url
        if "login" in current_url or "auth" in current_url:
            return True
            
        return False
    except:
        return False

async def _extract_profile_link(result_item, name: str) -> Optional[str]:
    """Extract profile link from a search result item."""
    try:
        # Multiple selectors for profile links
        link_selectors = [
            'a[href*="/in/"]',
            '.app-aware-link[href*="/in/"]',
            '.entity-result__title-text a[href*="/in/"]'
        ]
        
        for selector in link_selectors:
            profile_link = result_item.locator(selector).first
            if await profile_link.count() > 0:
                href = await profile_link.get_attribute("href")
                if href:
                    # Clean the URL
                    if href.startswith("/"):
                        href = "https://www.linkedin.com" + href
                    # Remove tracking parameters
                    if "?" in href:
                        href = href.split("?")[0]
                    _log(f"    Found profile link: {href}")
                    return href
        return None
    except Exception as e:
        _log(f"    [WARNING] Error extracting profile link: {e}")
        return None

async def _navigate_and_scrape_profile(page: Page, profile_url: str, name: str) -> Optional[Dict[str, Any]]:
    """Navigate to profile and scrape data."""
    try:
        _log(f"    Navigating to profile...")
        
        # Navigate to the profile
        await page.goto(profile_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)
        
        # Check if we hit a profile view limit or are blocked
        if await page.locator('text="Profile unavailable"').count() > 0:
            _log(f"    [INFO] Profile unavailable for {name}")
            return None
        
        if await page.locator('text="This profile is not available"').count() > 0:
            _log(f"    [INFO] Profile not available for {name}")
            return None
        
        # Scrape profile data
        profile_data = await _scrape_linkedin_profile_data(page, name)
        
        if profile_data:
            profile_data["linkedin_url"] = profile_url
            _log(f"    [SUCCESS] Successfully scraped LinkedIn data for {name}")
            return profile_data
        else:
            _log(f"    [WARNING] Could not scrape detailed profile data for {name}")
            # Still return basic data with the URL
            return {"linkedin_url": profile_url}
        
    except Exception as e:
        _log(f"    [ERROR] Error navigating to profile: {e}")
        return None

async def _scrape_linkedin_profile_data(page: Page, name: str) -> Dict[str, Any]:
    """
    Scrapes detailed data from a LinkedIn profile page.
    """
    data = {}
    
    try:
        # Get job title
        title_selectors = [
            '.text-heading-xlarge',
            '.top-card-layout__title',
            '.pv-top-card--list > li',
            '.text-body-medium',
            'h1'
        ]
        
        for selector in title_selectors:
            title_element = page.locator(selector).first
            if await title_element.count() > 0:
                title_text = await title_element.text_content()
                if title_text and len(title_text.strip()) > 0:
                    data["job_title"] = title_text.strip()
                    break
        
        # Get company
        company_selectors = [
            '.top-card-layout__second-line',
            '.pv-top-card--experience-list-item',
            '[data-test-id="current-company"]',
            '.experience-list-item'
        ]
        
        for selector in company_selectors:
            company_element = page.locator(selector).first
            if await company_element.count() > 0:
                company_text = await company_element.text_content()
                if company_text and len(company_text.strip()) > 0:
                    data["company"] = company_text.strip()
                    break
        
        # Get about section
        about_selectors = [
            '.pv-about-section',
            '.pv-about__summary-text',
            '.display-flex .pv-shared-text-with-see-more',
            '.pv-about__summary-text'
        ]
        
        for selector in about_selectors:
            about_element = page.locator(selector).first
            if await about_element.count() > 0:
                about_text = await about_element.text_content()
                if about_text and len(about_text.strip()) > 0:
                    data["about"] = about_text.strip()
                    break
        
    except Exception as e:
        _log(f"    [WARNING] Error scraping profile details: {e}")
    
    return data
