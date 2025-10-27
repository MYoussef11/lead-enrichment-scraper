from typing import Dict, Any, Optional
from playwright.async_api import Page
import random
import re
import logging

BASE_URL = "https://transparentcalifornia.com/"

logger = logging.getLogger(__name__)


def _log(message: str):
    normalized = (message or "").lstrip()
    if normalized.startswith("[ERROR]"):
        logger.error(message)
    elif normalized.startswith("[WARNING]"):
        logger.warning(message)
    elif normalized.startswith("[DEBUG]"):
        logger.debug(message)
    else:
        logger.info(message)

async def find_and_scrape_salary_data(
    page: Page,
    name: str,
    employer: str
) -> Optional[Dict[str, Any]]:
    """
    Scrapes the latest salary data for a person from Transparent California.

    This function uses an existing Playwright page to search for an individual
    by name and employer. If a result is found, it scrapes the data from the
    first row of the results table.

    Args:
        page: An active Playwright Page object.
        name: The full name of the person to search for.
        employer: The public agency they work for.

    Returns:
        A dictionary containing the scraped salary data (e.g., year, total pay),
        or None if no definitive result is found.
    """
    try:
        _log(f"    Searching for: {name} at {employer}")
        
        # Navigate to the base URL with longer timeout
        await page.goto(BASE_URL, wait_until="networkidle", timeout=30000)
        await page.wait_for_timeout(2000)  # Additional buffer

        # Multiple possible selectors for input fields
        name_selectors = [
            'input[name="name"]',
            'input[placeholder*="name"]',
            'input[placeholder*="Name"]',
            '#name',
            '.search-name input'
        ]
        
        employer_selectors = [
            'input[name="employer"]',
            'input[placeholder*="employer"]',
            'input[placeholder*="Employer"]',
            '#employer',
            '.search-employer input'
        ]

        # Find and fill name field
        name_field = None
        for selector in name_selectors:
            name_field = page.locator(selector).first
            if await name_field.count() > 0:
                try:
                    await name_field.wait_for(state="visible", timeout=5000)
                    break
                except:
                    name_field = None
                    continue
        
        if not name_field or await name_field.count() == 0:
            _log(f"    [ERROR] Could not find name input field for {name}")
            return None

        await name_field.fill("")
        await name_field.type(name, delay=random.uniform(50, 150))

        # Find and fill employer field
        employer_field = None
        for selector in employer_selectors:
            employer_field = page.locator(selector).first
            if await employer_field.count() > 0:
                try:
                    await employer_field.wait_for(state="visible", timeout=5000)
                    break
                except:
                    employer_field = None
                    continue

        if employer_field and await employer_field.count() > 0:
            await employer_field.fill("")
            await employer_field.type(employer, delay=random.uniform(50, 150))
        else:
            _log(f"    [WARNING] Could not find employer field, searching by name only")

        # Multiple possible selectors for submit button
        submit_selectors = [
            'button[type="submit"]',
            'input[type="submit"]',
            'button:has-text("Search")',
            '.btn-search',
            '[class*="search"] button',
            'form button'
        ]

        submit_button = None
        for selector in submit_selectors:
            submit_button = page.locator(selector).first
            if await submit_button.count() > 0 and await submit_button.is_visible():
                break
            else:
                submit_button = None

        if not submit_button:
            _log(f"    [ERROR] Could not find submit button for {name}")
            return None

        # Click and wait for navigation
        async with page.expect_navigation(wait_until="networkidle", timeout=15000):
            await submit_button.click()

        # Wait for results to load - multiple strategies
        await page.wait_for_timeout(3000)
        
        # Look for various result table selectors
        table_selectors = [
            "#employees_wrapper",
            ".dataTables_wrapper",
            "table",
            ".results-table",
            "[class*='table']"
        ]

        table_found = False
        for selector in table_selectors:
            try:
                await page.wait_for_selector(selector, state="visible", timeout=10000)
                table_found = True
                break
            except:
                continue

        if not table_found:
            # Check if we got a "no results" message
            no_results_selectors = [
                ':has-text("No results")',
                ':has-text("No matching")',
                ':has-text("0 results")'
            ]
            
            for selector in no_results_selectors:
                if await page.locator(selector).count() > 0:
                    _log(f"    No results found for {name}")
                    return None
            
            # If no table and no "no results" message, there might be an error
            _log(f"    [WARNING] Could not find results table for {name}")
            return None

        # Look for the first result row with multiple strategies
        row_selectors = [
            "table tbody tr:first-child",
            ".dataTable tbody tr:first-child",
            "tbody tr:first-child",
            "tr:first-child"
        ]

        first_row = None
        for selector in row_selectors:
            first_row = page.locator(selector).first
            if await first_row.count() > 0:
                break
            else:
                first_row = None

        if not first_row or await first_row.count() == 0:
            _log(f"    No data rows found for {name}")
            return None

        # Extract cell data
        cells = await first_row.locator("td, th").all_text_contents()
        cells = [re.sub(r'\s+', ' ', cell.strip()) for cell in cells if cell.strip()]
        
        _log(f"    Found {len(cells)} data cells for {name}")

        # More flexible parsing of the table structure
        result_data = {}
        
        # Try to identify columns by their content patterns
        for i, cell in enumerate(cells):
            cell_lower = cell.lower()
            
            # Name detection
            if any(word in cell_lower for word in [name.split()[0].lower(), name.split()[-1].lower()]):
                result_data["scraped_name"] = cell
            # Year detection (4-digit year)
            elif re.match(r'^\d{4}$', cell.strip()):
                result_data["year"] = cell
            # Money detection ($, numbers with commas)
            elif '$' in cell or (re.match(r'^[\d,]+\.?\d*$', cell.replace('$', '').replace(',', '')) and len(cell) > 2):
                if "total" in cell_lower or "pay" in cell_lower:
                    result_data["total_pay_and_benefits"] = cell
                elif "base" in cell_lower or "salary" in cell_lower:
                    result_data["base_pay"] = cell
                elif "benefits" in cell_lower:
                    result_data["benefits"] = cell
                else:
                    # Assign to first available money field
                    if "total_pay_and_benefits" not in result_data:
                        result_data["total_pay_and_benefits"] = cell
            # Job title detection (typically text without numbers)
            elif not re.search(r'\d', cell) and len(cell) > 3 and len(cell) < 100:
                if "job_title" not in result_data:
                    result_data["job_title"] = cell
            # Employer detection
            elif employer.lower() in cell_lower:
                result_data["employer"] = cell

        # Fallback: if we couldn't parse intelligently, use positional mapping for common table structures
        if not result_data and len(cells) >= 4:
            result_data = {
                "scraped_name": cells[0] if len(cells) > 0 else "",
                "job_title": cells[2] if len(cells) > 2 else "",
                "total_pay_and_benefits": cells[6] if len(cells) > 6 else cells[3] if len(cells) > 3 else "",
                "year": cells[7] if len(cells) > 7 else cells[4] if len(cells) > 4 else ""
            }

        # Only return if we found meaningful data
        if result_data and ("scraped_name" in result_data or "total_pay_and_benefits" in result_data):
            _log(f"    ✓ Successfully scraped data for {name}")
            return result_data
        else:
            _log(f"    ⚠ Found row but could not parse meaningful data for {name}")
            return None
        
    except Exception as e:
        _log(f"    [ERROR] An error occurred during Transparent CA search for {name}: {str(e)}")
        # Take a screenshot for debugging
        try:
            await page.screenshot(path=f"debug_transparentca_{name.replace(' ', '_')}.png", full_page=True)
            _log(f"    [DEBUG] Screenshot saved for {name}")
        except:
            pass
        return None
    
