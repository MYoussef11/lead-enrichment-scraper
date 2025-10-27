CREATE TABLE IF NOT EXISTS Contact (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    linkedin_url TEXT UNIQUE, -- Ensures no duplicate profiles
    name TEXT,
    email TEXT,
    about TEXT,
    job_title TEXT,
    company TEXT,
    -- Storing complex objects as JSON strings is a flexible approach for SQLite
    experiences TEXT, -- JSON array of experience objects
    educations TEXT,  -- JSON array of education objects
    interests TEXT,   -- JSON array of strings
    accomplishments TEXT -- JSON array of strings
);

CREATE TABLE IF NOT EXISTS Company (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE,
    public BOOLEAN,
    address TEXT,
    employee_count INTEGER,
    founded_year INTEGER,
    about TEXT
);

CREATE TABLE IF NOT EXISTS CRMLead (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    status TEXT,
    source TEXT, -- e.g., 'XLSX', 'Whova Event 2025'
    FOREIGN KEY (contact_id) REFERENCES Contact(id)
);

-- NEW: Table for storing salary data from Transparent California
CREATE TABLE IF NOT EXISTS Salary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id INTEGER UNIQUE, -- Each contact can only have one salary entry
    scraped_name TEXT,
    job_title TEXT,
    total_pay_and_benefits TEXT,
    year TEXT,
    scraped_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (contact_id) REFERENCES Contact(id)
);
