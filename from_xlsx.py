import openpyxl
from pathlib import Path
from typing import List, Dict, Any
from datetime import datetime


def read_leads_from_excel(file_path: Path) -> List[Dict[str, Any]]:
    """
    Reads lead data from an XLSX file and returns it as a list of dictionaries.

    This function is designed to be a self-contained utility. It handles the
    opening of the spreadsheet, parsing of rows, and basic data type conversion
    for compatibility (e.g., converting datetime objects to strings).

    Args:
        file_path: The Path object pointing to the .xlsx file.

    Returns:
        A list of dictionaries, where each dictionary represents a lead.

    Raises:
        FileNotFoundError: If the file at the specified path does not exist.
        ValueError: If the file is not a valid .xlsx file.
    """
    if not file_path.exists():
        raise FileNotFoundError(f"The specified lead file was not found at: {file_path}")

    if file_path.suffix.lower() != '.xlsx':
        raise ValueError(f"Invalid file type. Expected .xlsx, but found {file_path.suffix}")

    try:
        workbook = openpyxl.load_workbook(file_path)
        sheet = workbook.active
    except Exception as e:
        raise IOError(f"Failed to load the workbook. It may be corrupted or not a valid Excel file. Error: {e}")

    leads = []
    # Read the header row from the first row of the sheet.
    headers = [cell.value for cell in sheet[1]]

    # Iterate over all data rows.
    for row in sheet.iter_rows(min_row=2, values_only=True):
        lead_data = {}
        for header, value in zip(headers, row):
            if header:
                # Sanitize data types for broader compatibility.
                if isinstance(value, datetime):
                    lead_data[header] = value.isoformat()
                else:
                    lead_data[header] = value
        
        # Only add rows that contain some data.
        if any(lead_data.values()):
            leads.append(lead_data)

    return leads
