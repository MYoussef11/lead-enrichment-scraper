# Lead Generation and Enrichment Tool

This app is an automated, database-backed tool designed to gather, enrich, and manage a list of professional leads. It uses a Command-Line Interface (CLI) to orchestrate the process of scraping data from multiple sources, enriching it, storing it in a local SQLite database, and running AI-powered email campaigns.

## Key Features

*   **Persistent Database:** Uses a local SQLite database (crm.db) to store all lead data, ensuring progress is never lost.
*   **Multi-Source Ingestion:** Gathers initial leads from a local .xlsx file and scrapes full attendee lists from Whova event pages.
*   **Automated Data Enrichment:**
    *   Finds and scrapes key professional data from LinkedIn profiles.
    *   Finds and scrapes public salary data for leads in the California public sector.
*   **Intelligent RAG System:** Builds an in-memory FAISS vector index of all enriched leads, allowing for semantic querying.
*   **AI-Powered Email Campaigns** Uses the RAG system to generate highly personalized email drafts for targeted audiences.
*   **Professional CLI:** All operations are managed through a clean, user-friendly command-line interface with distinct commands for auth, scrape, query, and email.

## Prerequisites

*   Python 3.9+
*   Git for cloning the repository.
*   Access to a command-line terminal.

## Setup Instructions

Follow these steps to set up the project environment.

**1. Clone the Repository:**
```bash
git clone https://github.com/MYoussef11/lead-enrichment-scraper
cd lead-scraper
```

**2. Create and Activate a Python Virtual Environment:**
This isolates the project's dependencies.
```bash
# Create the environment
python -m venv .venv

# Activate the environment
# On Windows:
.venv\Scripts\activate
# On macOS/Linux:
source .venv/bin/activate
```

**3. Install Dependencies:**
Install all the required Python libraries from the `requirements.txt` file.
```bash
pip install -r requirements.txt
```

**4. Install Playwright Browsers:**
Playwright requires a one-time download of the browsers it uses for automation.
```bash
playwright install
```

## Configuration

The script requires credentials and API keys to function. These are managed securely via a `.env` file and are never committed to the repository.

**1. Create the `.env` file:**
Make a copy of the example configuration file.
```bash
# On Windows:
copy .env.example .env
# On macOS/Linux:
cp .env.example .env
```

**2. Edit the `.env` file:**
Open the newly created `.env` file and fill in the following values:

*   `LINKEDIN_EMAIL`: The email address for your LinkedIn account.
*   `LINKEDIN_PASSWORD`: The password for your LinkedIn account.
*   `OPENAI_API_KEY`: Your secret API key from OpenAI.
*   `PROTONMAIL_USER`: The email address for your ProtonMail account (must match the account logged into the Bridge).
*   `PROTONMAIL_PASSWORD`: The password for the ProtonMail Bridge application (not your main account password).

## Usage

**1. Authentication (One-Time Setup):**
This command is used to perform the initial, manual login for a data source (whova or linkedin). The script will open a browser and pause, allowing you to log in and solve any CAPTCHAs. It will then save the session to a local file for all future runs.

**Usage:**
```bash
python main.py auth <source>
```
**Example:**
```bash
python main.py auth whova
python main.py auth linkedin
```

**2. Scrape:**
This is the main data gathering and enrichment command. It runs the entire pipeline to populate and update the local `crm.db` database.

When this command runs, a browser window will open. This is intentional. It allows you to monitor the scraping process and solve any "I'm not a robot" (CAPTCHA) checks that may appear. You can minimize this window and the script will continue to run in the background.

**Usage (Runs all steps):**
```bash
python main.py scrape
```
**Advanced Usage (Skipping Steps):**
You can skip specific phases of the pipeline by using flags. This is useful for re-running only a specific enrichment step or for managing the workflow.

*   `--skip-xlsx`: Skips reading from the local spreadsheet.
*   `--skip-whova`: Skips scraping new leads from Whova.
*   `--skip-linkedin`: Skips the LinkedIn enrichment phase.
*   `--skip-salary`: Skips the Transparent CA salary enrichment phase.

**Examples:**

To run the entire pipeline EXCEPT the long Whova scrape:
```bash
python main.py scrape --skip-whova
```

To ONLY run the LinkedIn enrichment on your existing database:
```bash
python main.py scrape --skip-xlsx --skip-whova --skip-salary
```

**3. Query Mode:**
This command allows you to perform a powerful, natural-language semantic search against the contacts in your database. It is the primary tool for discovery and exploration.

**Usage:**
```bash
python main.py query "<your_question>" [--top-k <number>]
```
**Example:**
```bash
python main.py query "Find me project managers with experience in urban planning"
python main.py query "People who work for public utility companies" --top-k 20
```

**4. Email:**
This command manages the email generation and sending workflow. It has two main modes: generating new drafts from a query, or sending from a pre-existing draft file.

**A) To Generate New Drafts:**

Use the `--query` option to define your target audience. The script will find matching contacts, generate drafts, and save them to `out/campaign_drafts.json`.

*   **Generate drafts and then stop (for manual review):**
    ```bash
    python main.py email --query "Project Managers at Example Corp" --generate-only
    ```

*   **Generate drafts and immediately proceed to the sending confirmation:**
    ```bash
    python main.py email --query "Software engineers interested in AI"
    ```

**B) To Send from an Existing File:**

Use the `--send-from-file` option to send drafts that you have already generated and reviewed. This command skips the generation step entirely.

*   **Send all drafts from the default file:**
    ```bash
    python main.py email --send-from-file out/campaign_drafts.json
    ```