"""
Helper functions for dynamically loading siren types from CSV files
"""

import os
from pathlib import Path


def load_siren_types_from_folder(folder_name='Sirens'):
    """
    Dynamically loads siren types and their file paths from a folder containing CSV files.
    
    Args:
        folder_name (str): Name of the subdirectory containing siren CSV files.
                          Default is 'siren_data'. Can be a relative or absolute path.
    
    Returns:
        tuple: (SIREN_TYPES, SIREN_TYPES_FILES)
            - SIREN_TYPES (list): List of siren type names (filenames without .csv)
            - SIREN_TYPES_FILES (dict): Dictionary mapping siren type names to full file paths
    
    Example:
        If folder contains:
            siren_data/
                Type_A.csv
                Type_B.csv
                Emergency_Alert.csv
        
        Returns:
            SIREN_TYPES = ['Emergency_Alert', 'Type_A', 'Type_B']  # Alphabetically sorted
            SIREN_TYPES_FILES = {
                'Emergency_Alert': '/full/path/to/siren_data/Emergency_Alert.csv',
                'Type_A': '/full/path/to/siren_data/Type_A.csv',
                'Type_B': '/full/path/to/siren_data/Type_B.csv'
            }
    """
    # Get the directory where this script is located
    from pathlib import Path
        
        # Use user's documents folder + app folder
    script_dir = Path.cwd() 
#    script_dir = os.path.dirname(os.path.abspath(__file__))
#    script_dir = os.path.join(script_dir,'..')
    # Build path to the siren data folder (OS-independent)
    siren_folder_path = os.path.join('..',script_dir, folder_name)
    
    # Check if folder exists
    if not os.path.exists(siren_folder_path):
        raise FileNotFoundError(
            f"Siren data folder not found: {siren_folder_path}\n"
            f"Please create the '{folder_name}' directory and add your siren CSV files."
        )
    
    # Check if folder is actually a directory
    if not os.path.isdir(siren_folder_path):
        raise NotADirectoryError(
            f"Path exists but is not a directory: {siren_folder_path}"
        )
    
    # Find all CSV files in the folder
    csv_files = [f for f in os.listdir(siren_folder_path) if f.endswith('.csv')]
    
    if not csv_files:
        raise ValueError(
            f"No CSV files found in: {siren_folder_path}\n"
            f"Please add siren data CSV files to this directory."
        )
    
    # Build the SIREN_TYPES list and SIREN_TYPES_FILES dictionary
    SIREN_TYPES = []
    SIREN_TYPES_FILES = {}
    
    for csv_file in csv_files:
        # Get siren type name (filename without .csv extension)
        siren_type = os.path.splitext(csv_file)[0]
        
        # Get full path to the CSV file
        full_path = os.path.join(siren_folder_path, csv_file)
        
        # Add to lists
        SIREN_TYPES.append(siren_type)
        SIREN_TYPES_FILES[siren_type] = full_path
    
    # Sort alphabetically for consistency
    SIREN_TYPES.sort()
    
    # Print summary
    print(f"✅ Loaded {len(SIREN_TYPES)} siren types from: {siren_folder_path}")
    print(f"   Siren types found: {', '.join(SIREN_TYPES)}")
    
    return SIREN_TYPES, SIREN_TYPES_FILES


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
        # Load siren types from default folder
        SIREN_TYPES, SIREN_TYPES_FILES = load_siren_types_from_folder()
        
        # Display information
        get_siren_type_info(SIREN_TYPES, SIREN_TYPES_FILES)
        
        # Show how to access individual items
        print("\nExample Usage:")
        print(f"SIREN_TYPES = {SIREN_TYPES}")
        print(f"\nAccess file path for first type:")
        if SIREN_TYPES:
            first_type = SIREN_TYPES[0]
            print(f"  {first_type} → {SIREN_TYPES_FILES[first_type]}")
        
    except Exception as e:
        print(f"❌ Error: {e}")
        print("\nTo use this function:")
        print("1. Create a 'siren_data' folder in the same directory as this script")
        print("2. Add your siren CSV files to that folder")
        print("3. The function will automatically detect them")
