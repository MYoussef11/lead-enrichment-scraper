import smtplib
import json
import logging
from email.mime.text import MIMEText
from typing import List, Dict, Any

from openai import OpenAI

from config import (
    OPENAI_API_KEY,
    OPENAI_COMPLETION_MODEL,
    PROTONMAIL_USER,
    PROTONMAIL_PASSWORD,
    PROTONMAIL_BRIDGE_HOST,
    PROTONMAIL_BRIDGE_PORT,
)
from rag_system import RAGSystem

logger = logging.getLogger(__name__)

# --- Internal Helper Functions ---

def _build_llm_prompt(contact: Dict[str, Any], context_chunk: str) -> str:
    """
    Constructs a sophisticated, context-aware prompt for the LLM.

    Args:
        contact: The database record for the target contact.
        context_chunk: The rich text block retrieved from the RAG system.

    Returns:
        A fully constructed prompt ready for the OpenAI API.
    """
    instructions = (
        "You are a professional sales executive. Your task is to draft a concise, "
        "personalized, and compelling outreach email to a professional based on the "
        "provided context. The tone should be friendly but professional, briefly "
        "mention a shared interest or relevant experience from their profile, and end "
        "with a clear call to action. Do not fabricate information. Return ONLY a "
        "JSON object with two keys: 'subject' and 'body'."
    )
    
    task = f"Draft the email to {contact.get('name', 'this person')}."

    return f"{instructions}\n\n## CONTEXT ##\n{context_chunk}\n\n## TASK ##\n{task}"

# --- Public API Functions ---

def generate_email_drafts(
    contacts: List[Dict[str, Any]],
    rag_system: RAGSystem
) -> List[Dict[str, Any]]:
    """
    Generates personalized email drafts for a list of contacts using the RAG system.

    Args:
        contacts: A list of contact dictionaries from the database.
        rag_system: An initialized RAGSystem instance containing the knowledge base.

    Returns:
        A list of draft dictionaries. Each dictionary includes the recipient's
        email, name, subject, and body.
    """
    drafts = []
    if not OPENAI_API_KEY:
        logger.error("OpenAI API key is not configured. Cannot generate drafts.")
        return drafts

    client = OpenAI(api_key=OPENAI_API_KEY)
    total = len(contacts)

    for i, contact in enumerate(contacts):
        email_address = contact.get("email")
        name = contact.get("name")
        if not email_address or not name:
            continue

        logger.info("Generating draft for '%s' (%s/%s)...", name, i + 1, total)
        
        strategic_query = f"Gather context to write an outreach email to {name}, a professional at {contact.get('company')}."
        search_results = rag_system.search(strategic_query, k=1)
        
        if not search_results:
            logger.warning("Could not retrieve sufficient RAG context for %s. Skipping.", name)
            continue
        
        _score, _contact, context_chunk = search_results[0]
        llm_prompt = _build_llm_prompt(contact, context_chunk)
        
        try:
            response = client.chat.completions.create(
                model=OPENAI_COMPLETION_MODEL,
                messages=[{"role": "user", "content": llm_prompt}],
                temperature=0.7,
                response_format={"type": "json_object"}
            )
            draft_json_str = response.choices[0].message.content
            draft_content = json.loads(draft_json_str)
            
            drafts.append({
                "to": email_address,
                "name": name,
                "subject": draft_content.get("subject"),
                "body": draft_content.get("body")
            })
            logger.info("Draft for %s generated successfully.", name)
        except Exception as e:
            logger.error("Failed to generate email draft for %s: %s", name, e)
            continue
            
    return drafts


def send_emails(drafts: List[Dict[str, Any]]):
    """
    Sends a batch of email drafts after a final user confirmation.

    Args:
        drafts: A list of draft dictionaries to be sent.
    """
    if not drafts:
        logger.info("No email drafts were generated to send.")
        return

    logger.info("--- %s Email Drafts Ready for Review ---", len(drafts))
    for i, draft in enumerate(drafts):
        logger.info(
            "Draft %s/%s\nTo: %s\nSubject: %s\nBody:\n%s\n%s",
            i + 1,
            len(drafts),
            draft["to"],
            draft["subject"],
            draft["body"],
            "-" * 40,
        )

    user_input = input("Do you want to send these emails? (yes/no): ").strip().lower()

    if user_input != "yes":
        logger.info("Email sending aborted by user.")
        return

    logger.info("--- SENDING EMAILS ---")
    success_count = 0
    for draft in drafts:
        try:
            if not all([PROTONMAIL_USER, PROTONMAIL_PASSWORD, PROTONMAIL_BRIDGE_HOST]):
                logger.error("SMTP email credentials are not fully configured. Cannot send email.")
                break

            msg = MIMEText(draft['body'], "plain", "utf-8")
            msg['Subject'] = draft['subject']
            msg['From'] = PROTONMAIL_USER
            msg['To'] = draft['to']

            with smtplib.SMTP(PROTONMAIL_BRIDGE_HOST, PROTONMAIL_BRIDGE_PORT, timeout=20) as server:
                server.starttls()
                server.login(PROTONMAIL_USER, PROTONMAIL_PASSWORD)
                server.sendmail(PROTONMAIL_USER, [draft['to']], msg.as_string())
            logger.info("Email sent to %s.", draft['to'])
            success_count += 1
        except smtplib.SMTPAuthenticationError:
            logger.error("SMTP Authentication Failed for %s. Aborting.", draft['to'])
            break
        except Exception as e:
            logger.error("An unexpected error occurred while sending email to %s: %s", draft['to'], e)
            continue

    logger.info("--- Email Sending Complete ---")
    logger.info("Successfully sent %s of %s emails.", success_count, len(drafts))
