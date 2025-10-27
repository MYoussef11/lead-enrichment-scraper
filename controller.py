import sqlite3
import json
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional

# Set up logging
logger = logging.getLogger(__name__)

# Define paths at the module level for clarity.
DB_FILE = Path(__file__).parent / "crm.db"
SCHEMA_FILE = Path(__file__).parent / "schema.sql"

class Controller:
    """
    Manages all interactions with the SQLite database (crm.db).

    This class acts as a service layer that abstracts the database operations.
    It handles the initialization of the database schema and provides robust
    methods for creating, updating, and querying records.
    """
    def __init__(self, db_path: Path = DB_FILE, schema_path: Path = SCHEMA_FILE):
        """
        Initializes the Controller and ensures the database is set up.

        Args:
            db_path: The path to the SQLite database file.
            schema_path: The path to the .sql schema file.
        """
        self.db_path = db_path
        self.schema_path = schema_path
        self._initialize_database()

    def _get_connection(self) -> sqlite3.Connection:
        """Establishes and configures a connection to the SQLite database."""
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize_database(self):
        """
        Creates database tables from the schema file if they don't exist.
        """
        if not self.schema_path.exists():
            raise FileNotFoundError(f"Database schema file not found at: {self.schema_path}")

        with self._get_connection() as conn:
            with open(self.schema_path, 'r') as f:
                schema_script = f.read()
            conn.executescript(schema_script)
            conn.commit()
        logger.info("Database schema verified and ready.")

    def create_or_update_contact(self, contact_data: Dict[str, Any]):
        """
        Creates a new contact or updates an existing one using a robust key strategy.
        """
        # Sanitize data first: Convert lists/dicts to JSON strings.
        for key, value in contact_data.items():
            if isinstance(value, (list, dict)):
                contact_data[key] = json.dumps(value)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Determine the best key to find an existing record.
            existing = None
            if "id" in contact_data:
                cursor.execute("SELECT * FROM Contact WHERE id = ?", (contact_data["id"],))
                existing = cursor.fetchone()
            elif "linkedin_url" in contact_data and contact_data["linkedin_url"]:
                cursor.execute("SELECT * FROM Contact WHERE linkedin_url = ?", (contact_data["linkedin_url"],))
                existing = cursor.fetchone()
            elif "email" in contact_data and contact_data["email"]:
                cursor.execute("SELECT * FROM Contact WHERE email = ?", (contact_data["email"],))
                existing = cursor.fetchone()
            elif "name" in contact_data and contact_data["name"]:
                # For name matching, also check company to reduce false matches
                if "company" in contact_data and contact_data["company"]:
                    cursor.execute(
                        "SELECT * FROM Contact WHERE name = ? AND company = ?", 
                        (contact_data["name"], contact_data["company"])
                    )
                    existing = cursor.fetchone()
                else:
                    cursor.execute("SELECT * FROM Contact WHERE name = ?", (contact_data["name"],))
                    existing = cursor.fetchone()

            if existing:
                # --- UPDATE LOGIC ---
                existing_record = dict(existing)
                
                # Create a dictionary of the new data, filtering out any None values.
                new_data = {k: v for k, v in contact_data.items() if v is not None}

                # Start with the old record, and overwrite it with new data ONLY.
                # This preserves all original fields.
                merged_data = {**existing_record, **new_data}
                
                set_clause = ", ".join([f'"{k}" = ?' for k in merged_data.keys()])
                params = list(merged_data.values()) + [existing['id']]
                
                cursor.execute(f"UPDATE Contact SET {set_clause} WHERE id = ?", tuple(params))
                logger.debug(f"Updated contact: {contact_data.get('name', 'Unknown')}")
            else:
                # --- INSERT ---
                contact_data.pop('id', None)
                columns = [k for k, v in contact_data.items() if v is not None]
                values = [v for v in contact_data.values() if v is not None]
                
                if not columns: 
                    logger.warning("Attempted to insert contact with no data")
                    return

                cols_str = ", ".join([f'"{col}"' for col in columns])
                placeholders = ", ".join(["?"] * len(values))
                
                cursor.execute(f"INSERT INTO Contact ({cols_str}) VALUES ({placeholders})", tuple(values))
                logger.debug(f"Created new contact: {contact_data.get('name', 'Unknown')}")
            
            conn.commit()

    def create_or_update_salary_data(self, contact_id: int, salary_data: Dict[str, Any]):
        """
        Creates a new salary record or updates an existing one for a contact.
        
        Args:
            contact_id: The primary key of the contact to link the salary to.
            salary_data: A dictionary of the scraped salary information.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            
            # Check if a salary record for this contact already exists.
            cursor.execute("SELECT id FROM Salary WHERE contact_id = ?", (contact_id,))
            existing = cursor.fetchone()
            
            if existing:
                # Update existing salary record
                salary_id = existing['id']
                set_clause = ", ".join([f'"{k}" = ?' for k in salary_data.keys()])
                params = list(salary_data.values()) + [salary_id]
                
                cursor.execute(f"UPDATE Salary SET {set_clause} WHERE id = ?", tuple(params))
                logger.debug(f"Updated salary data for contact_id: {contact_id}")
            else:
                # Create new salary record
                columns = salary_data.keys()
                values = list(salary_data.values())
                
                # Add the foreign key to the data.
                columns = list(columns) + ['contact_id']
                values.append(contact_id)
                
                cols_str = ", ".join([f'"{col}"' for col in columns])
                placeholders = ", ".join(["?"] * len(values))

                cursor.execute(f"INSERT INTO Salary ({cols_str}) VALUES ({placeholders})", tuple(values))
                logger.debug(f"Created new salary data for contact_id: {contact_id}")
                
            conn.commit()
            
    def get_contacts_to_enrich_linkedin(self) -> List[Dict[str, Any]]:
        """
        Retrieves contacts from the DB that are missing key LinkedIn data.
        """
        with self._get_connection() as conn:
            # Get contacts that have a name but are missing the 'about' section,
            # which we take as a proxy for LinkedIn enrichment.
            query = 'SELECT * FROM Contact WHERE linkedin_url IS NULL'
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
            
    def get_contacts_to_enrich_salary(self) -> List[Dict[str, Any]]:
        """
        Retrieves public sector contacts that do not yet have a salary record.
        """
        with self._get_connection() as conn:
            # Remove c.affiliation references if column doesn't exist
            query = """
                SELECT c.* 
                FROM Contact c
                LEFT JOIN Salary s ON c.id = s.contact_id
                WHERE s.id IS NULL 
                AND (c.company LIKE '%city%' OR c.company LIKE '%county%' OR c.company LIKE '%state%' 
                    OR c.company LIKE '%government%' OR c.company LIKE '%public%')
            """
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    def get_all_contacts_with_salaries(self) -> List[Dict[str, Any]]:
        """
        Retrieves all contacts, joining their salary data if it exists.
        
        This is used for building the final RAG index.
        """
        with self._get_connection() as conn:
            query = """
                SELECT 
                    c.*, 
                    s.total_pay_and_benefits, 
                    s.year AS salary_year
                FROM Contact c
                LEFT JOIN Salary s ON c.id = s.contact_id
                ORDER BY c.name
            """
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
    
    def get_contact_by_name_and_company(self, name: str, company: str) -> Optional[Dict[str, Any]]:
        """
        Finds a contact by name and company for salary data association.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM Contact WHERE name = ? AND (company = ? OR affiliation = ?)",
                (name, company, company)
            )
            row = cursor.fetchone()
            return dict(row) if row else None
        
