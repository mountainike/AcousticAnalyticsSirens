"""
Ground-impedance sensitivity demo for Bruce, real Asheville-area terrain.

Two real sites (a steep ridge and a gentle/flat spot), each run through the
REAL production pipeline (CalculationJob -> StudyArea -> ContourLogic) for
both engines (ISO9613, Nord2000), under 2 ground-impedance conditions -
'all_hard' and 'all_soft' (helper_files/impedance_presets/) - with the
current/native 3DEP elevation data unchanged (no resampling/shifting/source
swap). This isolates ground-impedance sensitivity specifically.

Impedance preset is baked into StudyArea at construction time (unlike the ELV
raster, which is swappable post-hoc) - so this builds a FRESH CalculationJob
per (site, condition), reusing cached 3DEP/NLCD tiles already on disk from
prior studies at these two sites.

Contours are written to Cases/ground_impedance_study/<site>/<engine>/<cond>/.
"""
import sys, os
sys.path.insert(0, r"C:\Users\Mount\OneDrive\Documents\2025_webbased_modeling\GEETest\src")
os.chdir(r"C:\Users\Mount\OneDrive\Documents\2025_webbased_modeling\GEETest")

from SirenClass import Siren
from CalculationJob import CalculationJob
import ISO9613
import Nord2000

OUT_ROOT = "Cases/ground_impedance_study"

SITES = {
    "ridge": dict(lat=35.68296, lon=-82.46377, name="Ridge_Craggy"),
    "gentle": dict(lat=35.54502, lon=-82.65293, name="Gentle_Valley"),
}

GRID_PARAMS = dict(grid_spacing_m=100, calc_distance_m=3000)
CONDITIONS = ['all_hard', 'all_soft']


def run_site(site_key, site):
    print(f"\n{'#'*70}\n# SITE: {site_key} ({site['name']}) - {site['lat']}, {site['lon']}\n{'#'*70}")

    for cond in CONDITIONS:
        siren = Siren(
            name=site['name'], lat=site['lat'], lng=site['lon'], height_ft=50.0,
            source_level_file=r"Sirens\ASC_T-121.csv", siren_type="ASC_T-121",
            siren_id=f"{site_key}_siren",
        )

        base_params = dict(
            contour_mode='individual', acoustic_model='ISO9613',
            grid_spacing_m=GRID_PARAMS['grid_spacing_m'],
            calc_distance_m=GRID_PARAMS['calc_distance_m'],
            grid_height_m=1.5, temperature_c=20.0,
            relative_humidity_pct=50.0, atm_pressure_kpa=101.325,
            contour_levels=[60, 70, 80, 90, 100],
            metric='dBC',
            impedance_preset=cond,
            output_dir=os.path.join(OUT_ROOT, site_key, 'ISO9613', cond),
        )
        job = CalculationJob([siren], base_params)
        print(f"[{site_key}/{cond}] impedance_preset in effect: {job.study_area.impedance_preset}")

        for engine_name, engine_module in [('ISO9613', ISO9613), ('Nord2000', Nord2000)]:
            out_dir = os.path.join(OUT_ROOT, site_key, engine_name, cond)
            print(f"\n--- {site_key} / {engine_name} / {cond} -> {out_dir} ---")

            job.model_name = engine_name
            job.model = engine_module
            job.parameters['acoustic_model'] = engine_name
            job.parameters['output_dir'] = out_dir
            os.makedirs(out_dir, exist_ok=True)

            job.execute()


if __name__ == "__main__":
    for key, site in SITES.items():
        run_site(key, site)
    print("\n\nALL RUNS COMPLETE")
