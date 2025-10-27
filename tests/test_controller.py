import pytest
from pathlib import Path
from controller import Controller
from main import _is_public_sector_employer

@pytest.fixture
def sample_contact_data():
    """Provides sample contact data for database testing."""
    return {
        "name": "Jane Doe",
        "email": "jane.doe@example.com",
        "company": "City of Metropolis",
        "job_title": "Director of Urban Planning",
        "linkedin_url": "https://www.linkedin.com/in/janedoe",
        "about": "Passionate about sustainable city development."
    }

@pytest.fixture
def db_controller(tmp_path: Path):
    """
    Creates a temporary, clean database and Controller for each test.
    """
    temp_db_path = tmp_path / "test_crm.db"
    temp_schema_path = tmp_path / "schema.sql"
    
    # Copy the real schema to the temporary location for the test.
    with open("schema.sql", "r") as f_read, open(temp_schema_path, "w") as f_write:
        f_write.write(f_read.read())
        
    # Instantiate the Controller with the paths to our temporary files.
    controller_instance = Controller(db_path=temp_db_path, schema_path=temp_schema_path)
    
    return controller_instance


def test_create_and_get_contact(db_controller: Controller, sample_contact_data: dict):
    """Tests that a contact can be created and then retrieved correctly."""
    # Act: Create the contact in the temporary database.
    db_controller.create_or_update_contact(sample_contact_data)
    
    # Assert: Check that the contact was saved correctly.
    all_contacts = db_controller.get_all_contacts_with_salaries()
    assert len(all_contacts) == 1
    
    retrieved_contact = all_contacts[0]
    assert retrieved_contact["name"] == "Jane Doe"
    assert retrieved_contact["company"] == "City of Metropolis"

def test_update_contact_preserves_data(db_controller: Controller, sample_contact_data: dict):
    """Tests that updating a contact correctly merges data and preserves old fields."""
    # Arrange: Create the initial contact.
    db_controller.create_or_update_contact(sample_contact_data)
    
    # Act: Prepare new data for the same contact and update it.
    update_data = {
        "linkedin_url": "https://www.linkedin.com/in/janedoe", # The key to find the record.
        "job_title": "Senior Director", # The new data.
    }
    db_controller.create_or_update_contact(update_data)
    
    # Assert: Check that the final record is a correct merge.
    all_contacts = db_controller.get_all_contacts_with_salaries()
    assert len(all_contacts) == 1 # Should still be only one contact.
    
    updated_contact = all_contacts[0]
    assert updated_contact["name"] == "Jane Doe" # Original name is preserved.
    assert updated_contact["email"] == "jane.doe@example.com" # Original email is preserved.
    assert updated_contact["job_title"] == "Senior Director" # Field is correctly updated.

@pytest.mark.parametrize("employer_name, expected_result", [
    ("City of Metropolis", True),
    ("State of California", True),
    ("Private Company Inc.", False),
    (None, False),
])
def test_is_public_sector_employer(employer_name, expected_result):
    """Tests the public sector identification logic with various inputs."""
    assert _is_public_sector_employer(employer_name) == expected_result
