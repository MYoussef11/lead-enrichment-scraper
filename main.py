import typer
import time
import asyncio
import json
import random
import logging
from pathlib import Path
from rich.console import Console
from rich.table import Table
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from typing import Optional
from controller import Controller
from playwright.async_api import async_playwright
from config import (
    WHOVA_EVENT_URL,
    LEAD_FILE_PATH,
    LINKEDIN_STORAGE_STATE,
    WHOVA_STORAGE_STATE,
    LOG_LEVEL,
    LOG_FILE_PATH,
)
from from_xlsx import read_leads_from_excel
from from_whova import authenticate_whova, scrape_whova_attendees, verify_whova_login
from from_linkedin import authenticate_linkedin, find_and_scrape_linkedin_profile, verify_linkedin_login
from from_transparentca import find_and_scrape_salary_data
from rag_system import RAGSystem
from email_service import generate_email_drafts, send_emails


# --- Application Setup ---
app = typer.Typer(
    name="Lead Scraper",
    help="A CLI for scraping, enriching, and managing professional leads in a local CRM database."
)
console = Console()


def _configure_logging():
    if getattr(_configure_logging, "_configured", False):
        return
    log_level = getattr(logging, LOG_LEVEL.upper(), logging.INFO)
    handlers = [
        logging.StreamHandler(),
        logging.FileHandler(str(LOG_FILE_PATH), encoding="utf-8")
    ]
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers
    )
    _configure_logging._configured = True


_configure_logging()
logger = logging.getLogger(__name__)

controller = Controller()

# --- Internal Helper Functions ---
def _is_public_sector_employer(employer_name: Optional[str]) -> bool:
    """A simple heuristic to determine if an employer is a public sector entity."""
    if not isinstance(employer_name, str): 
        return False
    employer_lower = employer_name.lower()
    public_keywords = ["city of", "county of", "state of", "department of", 
                      "university of california", "california state university", 
                      "unified school district", "water district", "public utilities",
                      "municipal", "government"]
    return any(keyword in employer_lower for keyword in public_keywords)

def _get_processed_checkpoint(phase_name: str) -> set:
    """Get already processed items for a phase."""
    checkpoint_file = Path(f"out/checkpoint_{phase_name}.json")
    if checkpoint_file.exists():
        with open(checkpoint_file, 'r') as f:
            return set(json.load(f))
    return set()

def _save_processed_checkpoint(phase_name: str, processed_items: set):
    """Save processed items for a phase."""
    Path("out").mkdir(exist_ok=True)
    checkpoint_file = Path(f"out/checkpoint_{phase_name}.json")
    with open(checkpoint_file, 'w') as f:
        json.dump(list(processed_items), f)

# --- CLI Commands ---

@app.command()
def auth(source: str = typer.Argument(..., help="The source to authenticate with: 'whova' or 'linkedin'.")):
    """Handles the manual, one-time authentication for a specific data source."""
    console.print(f"[bold blue]--- Starting Authentication for: {source.upper()} ---[/bold blue]")

    async def _auth():
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=False, 
                slow_mo=500,
                args=['--start-maximized']
            )
            try:
                if source.lower() == 'whova':
                    await authenticate_whova(browser, WHOVA_EVENT_URL, WHOVA_STORAGE_STATE)
                elif source.lower() == 'linkedin':
                    await authenticate_linkedin(browser, LINKEDIN_STORAGE_STATE)
                else:
                    console.print(f"[bold red]Error:[/bold red] Unknown source '{source}'.")
            except Exception as e:
                console.print(f"[bold red]Authentication failed:[/bold red] {e}")
            finally:
                await browser.close()
    
    asyncio.run(_auth())
    console.print(f"[bold green]--- {source.upper()} Authentication Complete ---[/bold green]")


@app.command()
def scrape(
    skip_xlsx: bool = typer.Option(False, "--skip-xlsx", help="Skip the initial ingestion from the XLSX file."),
    skip_whova: bool = typer.Option(False, "--skip-whova", help="Skip scraping new leads from Whova."),
    skip_linkedin: bool = typer.Option(False, "--skip-linkedin", help="Skip the LinkedIn enrichment phase."),
    skip_salary: bool = typer.Option(False, "--skip-salary", help="Skip the Transparent CA salary enrichment phase.")
):
    """
    Runs the data ingestion and enrichment pipeline with optional steps.
    """
    console.print("[bold blue]--- Starting Full Scraping and Enrichment Pipeline ---[/bold blue]")

    # --- Phase 1: XLSX Ingestion ---
    if not skip_xlsx:
        try:
            console.print("\n[bold]Phase 1: Ingesting leads from XLSX file...[/bold]")
            if not LEAD_FILE_PATH.exists():
                console.print(f"[bold red]Error:[/bold red] XLSX file not found at {LEAD_FILE_PATH}")
            else:
                xlsx_leads = read_leads_from_excel(LEAD_FILE_PATH)
                with Progress(
                    SpinnerColumn(),
                    TextColumn("[progress.description]{task.description}"),
                    BarColumn(),
                    TaskProgressColumn(),
                    transient=True,
                ) as progress:
                    task = progress.add_task("Processing XLSX leads...", total=len(xlsx_leads))
                    
                    for lead in xlsx_leads:
                        controller.create_or_update_contact({
                            "name": lead.get("Full Name"),
                            "email": lead.get("Email"),
                            "company": lead.get("Company"),
                            "job_title": lead.get("Position")
                        })
                        progress.update(task, advance=1)
                
                console.print(f"[green]Success:[/green] Ingested or updated {len(xlsx_leads)} leads from {LEAD_FILE_PATH}.")
        except Exception as e:
            console.print(f"[bold red]Error during XLSX ingestion:[/bold red] {e}")
    else:
        console.print("\n[yellow]Skipping Phase 1: XLSX Ingestion.[/yellow]")

    # --- Asynchronous Scraping Pipeline ---
    async def _run_scraping_pipeline():
        """Handles all browser-based scraping operations."""
        from playwright.async_api import async_playwright
        
        browser_needed = not all([skip_whova, skip_linkedin, skip_salary])
        if not browser_needed:
            console.print("\n[yellow]All browser-based scraping phases are skipped.[/yellow]")
            return

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=False, 
                slow_mo=100,
                args=[
                    '--start-maximized',
                    '--disable-blink-features=AutomationControlled',
                    '--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
                ]
            )

            # --- Phase 2: Whova Scraping ---
            if not skip_whova:
                console.print("\n[bold]Phase 2: Scraping new leads from Whova...[/bold]")
                try:
                    context = await browser.new_context(
                        storage_state=str(WHOVA_STORAGE_STATE) if WHOVA_STORAGE_STATE.exists() else None,
                        viewport={'width': 1920, 'height': 1080}
                    )

                    # start tracing for this context (so trace file will include captcha traces)
                    try:
                        await context.tracing.start(screenshots=True, snapshots=True, sources=True)
                        setattr(context, "_trace_started_for_whova", int(time.time()))
                        logger.debug("Whova context tracing started.")
                    except Exception:
                        pass

                    page = await context.new_page()
                    setattr(page, "_interactive", True)

                    login_verified = False
                    try:
                        await page.goto(WHOVA_EVENT_URL, wait_until="domcontentloaded", timeout=30000)
                        await page.wait_for_timeout(3000)
                        login_verified = await verify_whova_login(page)
                    except Exception as e:
                        console.print(f"  [yellow]Unable to load Whova event automatically ({e}).[/yellow]")

                    if not login_verified:
                        console.print("  Whova session not active. Manual login required.")
                        console.print("  Complete the login in the browser window, then press Enter here to resume.")
                        await asyncio.to_thread(input, "  Press Enter after you finish logging into Whova: ")
                        try:
                            await page.goto(WHOVA_EVENT_URL, wait_until="domcontentloaded", timeout=30000)
                            await page.wait_for_timeout(3000)
                        except Exception as e:
                            console.print(f"  [yellow]Warning: could not reload Whova page to verify login ({e}).[/yellow]")
                        login_verified = await verify_whova_login(page)

                    if not login_verified:
                        console.print("[red]Error: Whova login could not be confirmed. Skipping Whova scraping.[/red]")
                    else:
                        try:
                            await context.storage_state(path=str(WHOVA_STORAGE_STATE))
                        except Exception as e:
                            console.print(f"  [yellow]Warning: could not persist Whova session: {e}[/yellow]")

                    try:
                        if login_verified:
                            whova_leads = await scrape_whova_attendees(page, WHOVA_EVENT_URL)
                            if whova_leads:
                                for lead in whova_leads:
                                    name = (lead.get("name") or "").strip() or None
                                    company = (lead.get("affiliation") or "").strip() or None
                                    job_title = (lead.get("job_title") or "").strip() or None

                                    if not name:
                                        continue

                                    standardized_lead = {"name": name}
                                    if company:
                                        standardized_lead["company"] = company
                                    if job_title:
                                        standardized_lead["job_title"] = job_title

                                    controller.create_or_update_contact(standardized_lead)
                                console.print(f"[green]Success:[/green] Processed and saved {len(whova_leads)} leads from Whova.")
                            else:
                                console.print("[yellow]Warning:[/yellow] No leads found from Whova.")
                    except Exception as e:
                        console.print(f"[red]Whova scraping error: {e}. Continuing...[/red]")
                    finally:
                        # Stop tracing and save file BEFORE closing context
                        try:
                            ts = getattr(context, "_trace_started_for_whova", None)
                            trace_path = f"out/whova-trace-{ts}.zip" if ts else "out/whova-trace.zip"
                            await context.tracing.stop(path=trace_path)
                            logger.debug("Saved Whova trace to %s", trace_path)
                        except Exception as e:
                            logger.debug("Failed to stop tracing: %s", e)

                        await context.close()

                except Exception as e:
                    console.print(f"Error during Whova setup: {e}", markup=False, style="bold red")
                    console.print("[yellow]Continuing to next phase...[/yellow]")


            # --- Phase 3: LinkedIn Enrichment ---
            if not skip_linkedin:
                console.print("\n[bold]Phase 3: Enriching contacts with LinkedIn data...[/bold]")
                context = None
                try:
                    context = await browser.new_context(
                        storage_state=str(LINKEDIN_STORAGE_STATE) if LINKEDIN_STORAGE_STATE.exists() else None,
                        viewport={'width': 1920, 'height': 1080},
                        user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
                    )
                    page = await context.new_page()
                    setattr(page, "_interactive", True)

                    console.print("  Checking LinkedIn session...")
                    logged_in = False
                    try:
                        await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=15000)
                        logged_in = await verify_linkedin_login(page)
                    except Exception as e:
                        console.print(f"  [yellow]Unable to load LinkedIn feed automatically ({e}).[/yellow]")

                    if not logged_in:
                        console.print("  LinkedIn session not active. Manual login required.")
                        try:
                            await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
                        except Exception as e:
                            console.print(f"  [yellow]Warning: unable to open LinkedIn login page automatically ({e}).[/yellow]")
                        console.print("  Complete the login in the browser window, then press Enter here to resume.")
                        await asyncio.to_thread(input, "  Press Enter after you finish logging into LinkedIn: ")
                        try:
                            await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
                            await page.wait_for_timeout(3000)
                        except Exception as e:
                            console.print(f"  [yellow]Warning: could not reload LinkedIn feed to verify login ({e}).[/yellow]")
                        logged_in = await verify_linkedin_login(page)

                    if not logged_in:
                        console.print("[red]Error: LinkedIn login could not be confirmed. Skipping LinkedIn enrichment.[/red]")
                    else:
                        console.print("[green]LinkedIn session verified[/green]")
                        try:
                            await context.storage_state(path=str(LINKEDIN_STORAGE_STATE))
                        except Exception as e:
                            console.print(f"  [yellow]Warning: could not persist LinkedIn session: {e}[/yellow]")

                        leads_to_enrich = controller.get_contacts_to_enrich_linkedin()
                        total = len(leads_to_enrich)

                        if total == 0:
                            console.print("[green]No contacts need LinkedIn enrichment.[/green]")
                        else:
                            console.print(f"Found {total} contacts needing LinkedIn enrichment.")

                            success_count = 0
                            processed_count = 0
                            linkedin_aborted = False

                            for i, lead in enumerate(leads_to_enrich):
                                if page.is_closed():
                                    console.print("    [yellow]LinkedIn browser window was closed. Stopping LinkedIn enrichment.[/yellow]")
                                    linkedin_aborted = True
                                    break

                                processed_count += 1
                                console.print(f"  Processing LinkedIn for: '{lead['name']}' ({i+1}/{total})...")

                                try:
                                    linkedin_data = await find_and_scrape_linkedin_profile(
                                        page, lead['name'], lead.get('company', '')
                                    )
                                    if linkedin_data:
                                        linkedin_data['id'] = lead['id']
                                        controller.create_or_update_contact(linkedin_data)
                                        success_count += 1
                                        console.print(f"    [green]Enriched {lead['name']}[/green]")
                                    else:
                                        console.print(f"    [yellow]No LinkedIn data found for {lead['name']}[/yellow]")

                                    delay = random.uniform(5, 10)
                                    console.print(f"    Waiting {delay:.1f} seconds before next search...")
                                    await asyncio.sleep(delay)

                                    if processed_count % 10 == 0:
                                        long_delay = random.uniform(30, 60)
                                        console.print(f"    [yellow]Taking longer break ({long_delay:.1f}s) to avoid rate limiting...[/yellow]")
                                        await asyncio.sleep(long_delay)

                                except Exception as e:
                                    message = str(e).lower()
                                    if "page has been closed" in message or "browser has been closed" in message or "target closed" in message:
                                        console.print("    [yellow]LinkedIn browser window was closed. Stopping LinkedIn enrichment.[/yellow]")
                                        linkedin_aborted = True
                                        break

                                    console.print(f"    [red]Error processing {lead['name']}: {e}[/red]")
                                    await asyncio.sleep(random.uniform(3, 6))
                                    continue

                            if linkedin_aborted:
                                console.print("[yellow]LinkedIn enrichment aborted early because the browser window was closed.[/yellow]")
                            else:
                                console.print(f"[green]Success:[/green] Enriched {success_count} of {total} contacts from LinkedIn.")
                except Exception as e:
                    console.print(f"[bold red]Error during LinkedIn enrichment setup:[/bold red] {e}")
                finally:
                    if context:
                        try:
                            await context.close()
                        except Exception:
                            pass
            else:
                console.print("\n[yellow]Skipping Phase 3: LinkedIn Enrichment.[/yellow]")
            # --- Phase 4: Transparent CA Enrichment ---
            if not skip_salary:
                console.print("\n[bold]Phase 4: Enriching contacts with Transparent CA salary data...[/bold]")
                try:
                    context = await browser.new_context(
                        viewport={'width': 1920, 'height': 1080}
                    )
                    page = await context.new_page()
                    setattr(page, "_interactive", True)
                    
                    # Use checkpoint system for salary data
                    processed_salary = _get_processed_checkpoint("salary")
                    all_leads_to_check = controller.get_contacts_to_enrich_salary()
                    public_leads = [lead for lead in all_leads_to_check 
                                  if _is_public_sector_employer(lead.get('company')) 
                                  and lead['id'] not in processed_salary]
                    total = len(public_leads)
                    
                    if total == 0:
                        console.print("[green]No contacts need salary enrichment.[/green]")
                    else:
                        console.print(f"Found {total} public contacts requiring a salary check.")
                        
                        success_count = 0
                        with Progress(
                            SpinnerColumn(),
                            TextColumn("[progress.description]{task.description}"),
                            BarColumn(),
                            TaskProgressColumn(),
                            transient=True,
                        ) as progress:
                            task = progress.add_task("Searching salary data...", total=total)
                            
                            for i, lead in enumerate(public_leads):
                                progress.update(task, description=f"Processing: {lead['name'][:20]}...")
                                try:
                                    salary_data = await find_and_scrape_salary_data(
                                        page, lead['name'], lead.get('company', '')
                                    )
                                    if salary_data:
                                        controller.create_or_update_salary_data(lead['id'], salary_data)
                                        success_count += 1
                                    
                                    # Save checkpoint
                                    processed_salary.add(lead['id'])
                                    _save_processed_checkpoint("salary", processed_salary)
                                    
                                    # Delay between requests
                                    await asyncio.sleep(random.uniform(1, 3))
                                    
                                except Exception as e:
                                    console.print(f"    [red]Error processing {lead['name']}: {e}[/red]")
                                
                                progress.update(task, advance=1)
                        
                        console.print(f"[green]Success:[/green] Found and saved salary data for {success_count} of {total} public contacts.")
                    
                    await context.close()
                    
                except Exception as e:
                    console.print(f"[bold red]Error during Transparent CA enrichment:[/bold red] {e}")
            else:
                console.print("\n[yellow]Skipping Phase 4: Transparent CA Enrichment.[/yellow]")

            await browser.close()

    # Run the async scraping pipeline
    asyncio.run(_run_scraping_pipeline())
    console.print("\n[bold green]--- SCRAPING PIPELINE COMPLETE ---[/bold green]")


@app.command()
def query(
    question: str = typer.Argument(..., help="A natural language query to run against the contact database."),
    top_k: int = typer.Option(5, "--top-k", "-k", help="The number of top results to return.")
):
    """
    Runs a semantic query against all contacts in the database and displays the
    top k results.
    """
    console.print("[bold blue]--- Running RAG System Query ---[/bold blue]")
    
    all_contacts = controller.get_all_contacts_with_salaries()
    if not all_contacts:
        console.print("[bold red]Error:[/bold red] Database contains no contacts to query.")
        return
        
    rag = RAGSystem(all_contacts)
    search_results = rag.search(question, k=top_k)
    
    if not search_results:
        console.print(f"No relevant results found for query: '{question}'")
        return

    table = Table(title=f"Top {len(search_results)} of {len(all_contacts)} Contacts for: '{question}'")
    table.add_column("Score", style="cyan")
    table.add_column("Name", style="magenta")
    table.add_column("Job Title")
    table.add_column("Company")

    for score, contact, _ in search_results:
        table.add_row(
            f"{score:.4f}",
            contact.get('name'),
            contact.get('job_title'),
            contact.get('company')
        )
    
    console.print(table)


@app.command()
def email(
    target_query: Optional[str] = typer.Option(None, "--query", "-q", help="A natural language query to find and generate drafts for."),
    generate_only: bool = typer.Option(False, "--generate-only", help="Generate drafts and save to the file without proceeding to send."),
    send_from_file: Optional[str] = typer.Option(None, "--send-from-file", help="Send all emails from a specified draft file, skipping generation.")
):
    """
    Manages email campaigns: generates new drafts from a query or sends
    drafts from a file. New drafts are always accumulated.
    """
    console.print("[bold blue]--- Email Campaign ---[/bold blue]")
    draft_file_path = Path("out/campaign_drafts.json")

    # --- Workflow 1: Send from a pre-existing file ---
    if send_from_file:
        console.print(f"Attempting to send all emails from draft file: {send_from_file}")
        try:
            with open(send_from_file, "r", encoding="utf-8") as f:
                drafts_to_send = json.load(f)
            send_emails(drafts_to_send)
        except FileNotFoundError:
            console.print(f"[bold red]Error:[/bold red] Draft file not found at {send_from_file}")
        return

    # --- Workflow 2: Generate new drafts from a query ---
    if not target_query:
        console.print("[bold red]Error:[/bold red] To generate new drafts, you must provide a query using the --query option.")
        return

    # --- Step 1: Find the Target Audience ---
    console.print(f"\n[bold]Step 1: Finding contacts matching query...[/bold]")
    all_contacts = controller.get_all_contacts_with_salaries()
    if not all_contacts:
        console.print("[bold red]Error:[/bold red] Database contains no contacts.")
        return
        
    rag = RAGSystem(all_contacts)
    search_results = rag.search(target_query, k=10)
    
    if not search_results:
        console.print(f"No relevant contacts found for query: '{target_query}'")
        return

    contacts_to_email = [contact for _, contact, _ in search_results if contact.get("email")]
    if not contacts_to_email:
        console.print("Found matching contacts, but none have an email address.")
        return

    # --- Step 2: Confirm Audience with User ---
    console.print(f"\nFound {len(contacts_to_email)} contact(s) with emails to target:")
    table = Table(title="Target Audience for Email Campaign")
    table.add_column("Name", style="magenta")
    table.add_column("Job Title")
    table.add_column("Company")
    for contact in contacts_to_email:
        table.add_row(contact.get('name'), contact.get('job_title'), contact.get('company'))
    console.print(table)
    
    user_confirmation = input(f"Do you want to generate email drafts for these {len(contacts_to_email)} contacts? (yes/no): ").strip().lower()
    if user_confirmation != 'yes':
        console.print("Campaign generation aborted by user.")
        return

    # --- Step 3: Generate and ACCUMULATE Drafts ---
    console.print("\n[bold]Step 2: Generating and Saving Email Drafts...[/bold]")
    new_drafts = generate_email_drafts(contacts_to_email, rag)
    
    existing_drafts = []
    if draft_file_path.exists():
        try:
            with open(draft_file_path, "r", encoding="utf-8") as f:
                existing_drafts = json.load(f)
        except json.JSONDecodeError:
            console.print(f"[yellow]Warning:[/yellow] Could not read existing draft file. It will be overwritten.")
            
    all_drafts = existing_drafts + new_drafts
    
    Path("out").mkdir(exist_ok=True)
    with open(draft_file_path, "w", encoding="utf-8") as f:
        json.dump(all_drafts, f, indent=2, ensure_ascii=False)
    console.print(f"[green]Success:[/green] {len(new_drafts)} new drafts generated and added to {draft_file_path}. Total drafts in file: {len(all_drafts)}.")
    
    if generate_only:
        console.print("\n--generate-only flag is set. Exiting without sending.")
        return
        
    # --- Step 4: Send ONLY the NEWLY generated emails ---
    send_emails(new_drafts)


if __name__ == "__main__":
    app()
