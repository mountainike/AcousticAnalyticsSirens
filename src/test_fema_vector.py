# test_fema_vector.py

from StudyArea_class import StudyArea
from FEMA_vector_analysis import (
    calculate_fema_compliance_vector,
    load_acoustic_contour_from_geojson,
    get_test_epz,
    export_compliance_to_geojson
)

# 1. Create StudyArea with census data
lower_left = (-82.679181, 35.479359)
upper_right = (-82.356938, 35.741781)

study_area = StudyArea(
    lower_left=lower_left,
    upper_right=upper_right,
    calcCensus=True  # This loads census_gdf
)

# 2. Load your combined acoustic contours
# (Assuming you've already generated these)
contour_60dbc = load_acoustic_contour_from_geojson(
    'GIS_out\\Combined_Contours_dbc.geojson',
    level=60.0
)

contour_70dbc = load_acoustic_contour_from_geojson(
    'GIS_out\\Combined_Contours_dbc.geojson',
    level=70.0
)

# 3. Get EPZ boundary
# For now, adjust the hardcoded coordinates at the top of FEMA_vector_analysis.py
# to match your study area center
epz_boundary = get_test_epz()

# 4. Run the analysis
result = calculate_fema_compliance_vector(
    census_gdf=study_area.census_gdf,
    acoustic_contour_60dbc=contour_60dbc,
    acoustic_contour_70dbc=contour_70dbc,
    epz_boundary=epz_boundary
)

# 5. View results
result.print_summary()

# 6. Export for visualization in your GUI
export_compliance_to_geojson(
    result,
    compliant_filename='fema_compliant.geojson',
    noncompliant_filename='fema_noncompliant.geojson'
)

# 7. Access detailed data if needed
print(f"\nFirst few blocks:")
for block in result.block_details[:5]:
    print(f"  Block {block['geoid']}: "
          f"{block['compliant_population']:.0f}/{block['total_population']:.0f} people compliant")