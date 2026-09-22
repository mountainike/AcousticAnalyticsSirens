"""
Helper functions for dynamically loading siren types from CSV files.

Two file formats are auto-detected per file (no filename convention - a
file can be either format, identified purely by its row-2 header shape):

- Omnidirectional (original format):
    Row 1: Name:,<siren_name>
    Row 2: Freq,Level
    Row 3+: <frequency>,<level> pairs (one spectrum, same at every angle)

- Directional (adds a horizontal polar pattern):
    Row 1: Name:,<siren_name>
    Row 2: Freq,<angle_1>,<angle_2>,...  (degrees, 0 = the horn's own
           boresight/front - the direction printed on the manufacturer's
           polar chart, NOT a compass bearing. A per-instance "Direction"
           field elsewhere in the GUI records which compass bearing that
           0-degree mark actually points to for a given placed siren.)
    Row 3+: <frequency>,<level at angle_1>,<level at angle_2>,...
           Levels are absolute dB measured at 100 ft (this app's existing
           reference distance - see CalculationJob._create_validation_receiver),
           same -999 "not measured" sentinel as the omnidirectional format.

The siren's canonical NAME is read from each file's own Name: row, not
from its filename - the filename is just whatever the file happens to be
called on disk. Two files claiming the same Name: is a real, silent-wrong-
data risk (whichever loads last would win with no warning), so it's
checked for and rejected at startup rather than resolved by guessing.
"""

import os
import csv
from pathlib import Path


def _peek_siren_csv_header(file_path):
    """
    Reads just enough of a siren CSV to determine its name and format,
    without parsing the full frequency/level table.

    Returns:
        tuple: (name, is_directional)

    Raises:
        ValueError: If the file's header rows don't match either known format.
    """
    with open(file_path, 'r', newline='') as f:
        reader = csv.reader(f)
        rows = []
        for row in reader:
            rows.append(row)
            if len(rows) >= 2:
                break

    if len(rows) < 2:
        raise ValueError(f"File has fewer than 2 rows: {file_path}")

    name_row, header_row = rows[0], rows[1]

    if not (name_row and name_row[0].strip().lower().startswith('name:')):
        raise ValueError(
            f"Expected row 1 to start with 'Name:', found '{name_row[0] if name_row else ''}' in: {file_path}"
        )
    name = name_row[1].strip() if len(name_row) > 1 and name_row[1].strip() else Path(file_path).stem

    if not (header_row and header_row[0].strip().lower() in ('freq', 'frequency')):
        raise ValueError(
            f"Expected row 2 to start with 'Freq', found '{header_row[0] if header_row else ''}' in: {file_path}"
        )

    # Strip trailing empty cells (Excel-exported CSVs often pad rows with
    # trailing commas - see Sirens/ASC_T-121_directivity.csv).
    remaining = [c for c in header_row[1:] if c.strip() != '']

    if len(remaining) == 1 and remaining[0].strip().lower() == 'level':
        return name, False

    if len(remaining) >= 1:
        try:
            [float(c.strip()) for c in remaining]
        except ValueError:
            raise ValueError(
                f"Row 2 after 'Freq' must be either 'Level' (omnidirectional) or a list of "
                f"numeric angles (directional), found {remaining} in: {file_path}"
            )
        return name, True

    raise ValueError(f"Row 2 has no columns after 'Freq' in: {file_path}")


def load_siren_types_from_folder(folder_name='Sirens'):
    """
    Scans a folder of siren spec CSVs and builds the type registry, keyed
    by each file's own Name: field (not its filename).

    Args:
        folder_name (str): Name of the subdirectory containing siren CSV files.
                          Default is 'Sirens'. Can be a relative or absolute path.

    Returns:
        tuple: (SIREN_TYPES, SIREN_TYPE_FILES, SIREN_TYPE_DIRECTIONAL)
            - SIREN_TYPES (list): Siren type names (from each file's Name: row), alphabetically sorted
            - SIREN_TYPE_FILES (dict): name -> full file path
            - SIREN_TYPE_DIRECTIONAL (dict): name -> bool (True if the file has a directivity table)

    Raises:
        FileNotFoundError, NotADirectoryError: Same as before.
        ValueError: If any file's header doesn't match a known format, or if
            two files claim the same Name: - this is a real data-integrity
            problem (whichever loaded last would silently win), not
            something to resolve by guessing, so it's refused outright.
    """
    # Anchor off this script's own location (not the process cwd) so the
    # Sirens folder resolves correctly regardless of how/where main.py is
    # launched from.
    script_dir = Path(__file__).resolve().parent  # .../GEETest/src
    project_root = script_dir.parent               # .../GEETest
    siren_folder_path = os.path.join(project_root, folder_name)

    if not os.path.exists(siren_folder_path):
        raise FileNotFoundError(
            f"Siren data folder not found: {siren_folder_path}\n"
            f"Please create the '{folder_name}' directory and add your siren CSV files."
        )

    if not os.path.isdir(siren_folder_path):
        raise NotADirectoryError(
            f"Path exists but is not a directory: {siren_folder_path}"
        )

    csv_files = [f for f in os.listdir(siren_folder_path) if f.endswith('.csv')]

    if not csv_files:
        raise ValueError(
            f"No CSV files found in: {siren_folder_path}\n"
            f"Please add siren data CSV files to this directory."
        )

    SIREN_TYPE_FILES = {}
    SIREN_TYPE_DIRECTIONAL = {}
    name_to_source_file = {}  # for the duplicate-name error message below

    for csv_file in csv_files:
        full_path = os.path.join(siren_folder_path, csv_file)
        name, is_directional = _peek_siren_csv_header(full_path)

        if name in SIREN_TYPE_FILES:
            raise ValueError(
                f"Duplicate siren name '{name}' found in both "
                f"'{name_to_source_file[name]}' and '{csv_file}' (in {siren_folder_path}). "
                f"Each siren's Name: field must be unique across the whole folder - "
                f"rename one of the files' internal Name: value and try again."
            )

        SIREN_TYPE_FILES[name] = full_path
        SIREN_TYPE_DIRECTIONAL[name] = is_directional
        name_to_source_file[name] = csv_file

    SIREN_TYPES = sorted(SIREN_TYPE_FILES.keys())

    n_directional = sum(1 for v in SIREN_TYPE_DIRECTIONAL.values() if v)
    print(f"✅ Loaded {len(SIREN_TYPES)} siren types from: {siren_folder_path} "
          f"({n_directional} directional, {len(SIREN_TYPES) - n_directional} omnidirectional)")
    print(f"   Siren types found: {', '.join(SIREN_TYPES)}")

    return SIREN_TYPES, SIREN_TYPE_FILES, SIREN_TYPE_DIRECTIONAL


def get_siren_type_info(siren_types, siren_types_files):
    """
    Prints detailed information about loaded siren types.

    Args:
        siren_types (list): List of siren type names
        siren_types_files (dict): Dictionary mapping names to file paths
    """
    print("\n" + "="*60)
    print("SIREN TYPES CONFIGURATION")
    print("="*60)
    print(f"Total siren types: {len(siren_types)}\n")

    for siren_type in siren_types:
        file_path = siren_types_files[siren_type]
        file_exists = "✓" if os.path.exists(file_path) else "✗ MISSING"
        print(f"  {file_exists} {siren_type}")
        print(f"     → {file_path}")

    print("="*60 + "\n")


# Example usage and testing
if __name__ == "__main__":
    """
    Test the helper functions
    """
    try:
        SIREN_TYPES, SIREN_TYPE_FILES, SIREN_TYPE_DIRECTIONAL = load_siren_types_from_folder()
        get_siren_type_info(SIREN_TYPES, SIREN_TYPE_FILES)

        print("\nExample Usage:")
        print(f"SIREN_TYPES = {SIREN_TYPES}")
        if SIREN_TYPES:
            first_type = SIREN_TYPES[0]
            print(f"\nAccess file path for first type:")
            print(f"  {first_type} → {SIREN_TYPE_FILES[first_type]}")
            print(f"  Directional: {SIREN_TYPE_DIRECTIONAL[first_type]}")

    except Exception as e:
        print(f"❌ Error: {e}")
        print("\nTo use this function:")
        print("1. Create a 'Sirens' folder in the project root")
        print("2. Add your siren CSV files to that folder")
        print("3. The function will automatically detect them")
