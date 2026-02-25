# Acoustic Siren Analysis System - Architecture Documentation

**Author:** Bruce (with Claude assistance)  
**Date:** February 2026  
**Version:** 2.0 - Complete Refactored Architecture

---

## Table of Contents

1. [Overview](#overview)
2. [Design Philosophy](#design-philosophy)
3. [Core Components](#core-components)
4. [Data Flow](#data-flow)
5. [Calculation Workflow](#calculation-workflow)
6. [File Descriptions](#file-descriptions)
7. [Usage Examples](#usage-examples)
8. [Key Design Decisions](#key-design-decisions)
9. [Performance Characteristics](#performance-characteristics)
10. [Integration Guide](#integration-guide)

---

## Overview

This system performs acoustic propagation analysis for outdoor warning sirens (emergency alerting systems). It calculates sound pressure levels at arbitrary receiver locations considering:

- **Geometric spreading** (divergence)
- **Atmospheric absorption**
- **Ground effects** (impedance-dependent)
- **Terrain screening** (diffraction over barriers)
- **Frequency-dependent propagation** (third-octave bands)

The system is designed for:
- **Municipal siren coverage analysis**
- **FEMA compliance verification**
- **Emergency planning zone (EPZ) studies**
- **Siren placement optimization**

### Key Capabilities

- **Multiple sirens** - analyze systems with any number of sirens
- **Multiple contour modes** - individual polar grids or combined rectangular grids
- **Validation receivers** - automatic 100-foot reference point testing
- **User-defined receivers** - named locations (hospitals, schools, etc.)
- **Vectorized calculations** - high performance for large grids
- **Flexible output** - contours, point values, validation reports

---

## Design Philosophy

### Unified Receiver Architecture

**Core Principle:** Everything is just a "Receiver" - a point in space where we calculate acoustic levels.

```python
# Grid point for contours
grid_point = Receiver(35.77, -78.63, 1.4)

# Validation point (100 feet from siren)
validation = Receiver(35.77, -78.63, 15.2, name="Siren 1 Validation")

# User-defined point
hospital = Receiver(35.77, -78.63, 1.4, name="Hospital")
```

The calculation engine treats **all receivers identically** - no special cases, no branching logic based on receiver type.

### Separation of Concerns

```
┌─────────────────┐
│  Receiver.py    │  Data structure (location + results)
└─────────────────┘

┌─────────────────┐
│ ReceiverGrid.py │  Geometry generation (polar/rectangular grids)
└─────────────────┘

┌─────────────────────┐
│ PropagationPaths.py │  Terrain/geometry pre-computation (vectorized)
└─────────────────────┘

┌──────────────────────────┐
│ UniversalAttenuation.py  │  Model-independent physics (divergence, atmospheric)
└──────────────────────────┘

┌─────────────┐
│ ISO9613.py  │  Model-specific physics (ground, screening)
└─────────────┘

┌──────────────────┐
│ CalculationJob.py│  Orchestration + frequency weighting
└──────────────────┘
```

Each module has a **single, clear responsibility**.

### Vectorization Strategy

**Vectorize what you can, loop through what you must:**

- ✅ **Fully vectorized:** Divergence, atmospheric absorption, distance calculations
- ✅ **Partially vectorized:** Ground attenuation (loop receivers, vectorize frequencies)
- ✅ **Partially vectorized:** Screening (loop receivers, vectorize frequencies)
- ❌ **Cannot vectorize:** Convex hull calculations (path-dependent geometry)

**Result:** Calculations that previously took 26 minutes now take 12 seconds.

---

## Core Components

### 1. Receiver (Receiver.py)

**Purpose:** Unified data structure for any calculation point.

```python
@dataclass
class Receiver:
    # Location (required)
    lat: float                              # Latitude (WGS84)
    lon: float                              # Longitude (WGS84)
    z_agl: float                            # Height above ground (meters)
    
    # Metadata (optional)
    name: Optional[str] = None              # "Hospital", "Siren 1 Validation"
    id: Optional[str] = None                # "user_hosp", "validation_siren1"
    
    # Results (filled by calculation engine)
    dBA: Optional[float] = None             # A-weighted level
    dBC: Optional[float] = None             # C-weighted level
    spectrum: Optional[np.ndarray] = None   # 22 third-octave band levels
    frequencies: Optional[np.ndarray] = None # [63, 80, 100, ..., 8000]
```

**Key Features:**
- Simple dataclass - no complex logic
- Results stored directly (no nested structures)
- Optional name/id for filtering
- Serializable (to_dict/from_dict methods)

**Usage:**
```python
# Anonymous grid point
r = Receiver(35.77, -78.63, 1.4)

# Named point
r = Receiver(35.77, -78.63, 1.4, name="Hospital", id="user_hosp")

# After calculation
print(f"{r.name}: {r.dBC:.1f} dBC")
```

---

### 2. ReceiverGrid (ReceiverGrid.py)

**Purpose:** Generate patterns of receivers for grid-based analysis.

**Functions:**

```python
def polar_grid(center_lat, center_lon, spacing_m, max_radius_m, z_agl=1.4) -> List[Receiver]
    """Create concentric rings around a center point."""

def rectangular_grid(lower_left, upper_right, spacing_m, z_agl=1.4) -> List[Receiver]
    """Create uniform coverage over an area."""

def from_coordinates(coordinates: List[Tuple]) -> List[Receiver]
    """Convert coordinate tuples to Receiver objects."""
```

**Grid Generation Details:**

**Polar Grid:**
- Concentric rings starting at `spacing_m` from center
- Number of points per ring calculated to maintain uniform spacing
- Uses azimuthal equidistant projection for accuracy at any latitude
- Center point (r=0) excluded

**Rectangular Grid:**
- Starts at lower-left corner
- Marches north and east using geodesic distance calculations
- Points do not extend beyond upper-right boundary
- Accounts for Earth's curvature

**Example:**
```python
from ReceiverGrid import polar_grid, rectangular_grid

# Polar grid around siren (individual contour mode)
grid = polar_grid(
    center_lat=35.7796,
    center_lon=-78.6382,
    spacing_m=100,
    max_radius_m=5000,
    z_agl=1.4
)
# Returns ~2000 Receiver objects

# Rectangular grid over study area (combined contour mode)
grid = rectangular_grid(
    lower_left=(-78.65, 35.77),
    upper_right=(-78.60, 35.80),
    spacing_m=100,
    z_agl=1.4
)
# Returns ~15000 Receiver objects
```

---

### 3. PropagationPaths (PropagationPaths.py)

**Purpose:** Pre-compute all geometry and terrain data for one source to many receivers (vectorized).

**This is where the 26 min → 12 sec speedup comes from.**

**Key Insight:** Terrain sampling is expensive (disk I/O). Do it **once** for all receivers, store the results, then use them repeatedly.

**Data Structure:**
```python
class PropagationPaths:
    source: Siren                           # The acoustic source
    receivers: List[Receiver]               # All receivers (could be 10,000+)
    n_paths: int                            # Number of receivers
    n_samples: int                          # Samples along each path (default 100)
    
    # Pre-computed geometry (vectorized)
    horizontal_distances: np.ndarray        # Shape: (n_receivers,)
    distances_3d: np.ndarray                # Shape: (n_receivers,)
    
    # Pre-computed terrain data (vectorized)
    impedance_samples: np.ndarray           # Shape: (n_receivers, n_samples)
    elevation_samples: np.ndarray           # Shape: (n_receivers, n_samples)
    distance_samples: np.ndarray            # Shape: (n_receivers, n_samples)
```

**Workflow:**
```python
paths = PropagationPaths(siren, receivers, study_area, n_samples=100)
paths.precompute_all()  # THE CRITICAL STEP

# Now all terrain data is in memory:
# - paths.impedance_samples has 100 ground impedance values along each path
# - paths.elevation_samples has 100 elevation values along each path
# - All vectorized - ready for fast calculations
```

**What Gets Pre-Computed:**

1. **Source elevation** (single lookup)
2. **Receiver elevations** (vectorized batch lookup)
3. **Horizontal distances** (vectorized Haversine calculation)
4. **3D distances** (vectorized: sqrt(horizontal² + vertical²))
5. **Impedance profiles** (vectorized: one call samples ALL paths)
6. **Elevation profiles** (vectorized: one call samples ALL paths)

**The Magic:**
```python
# OLD WAY (26 minutes for 10,000 receivers):
for receiver in receivers:
    impedance = study_area.line_samples(source, receiver, 'IMP')  # Disk I/O
    elevation = study_area.line_samples(source, receiver, 'ELV')  # Disk I/O
    # ... calculate ...

# NEW WAY (12 seconds for 10,000 receivers):
# ONE call gets ALL paths at once
impedance_samples = study_area.batch_line_samples(source, receivers, n_samples, 'IMP')
elevation_samples = study_area.batch_line_samples(source, receivers, n_samples, 'ELV')
# Now in memory, use repeatedly
```

---

### 4. UniversalAttenuation (UniversalAttenuation.py)

**Purpose:** Calculate model-independent acoustic attenuations (divergence and atmospheric).

**Functions:**

```python
def calculate_universal_attenuations(paths, frequencies, parameters) -> dict:
    """
    Calculate divergence and atmospheric attenuation.
    
    Returns:
        {
            'divergence': np.ndarray,    # (n_receivers, n_frequencies)
            'atmospheric': np.ndarray    # (n_receivers, n_frequencies)
        }
    """
```

**Divergence (Spherical Spreading):**
```python
Adiv = 20 * log10(distance / 30.48)  # Reference distance = 100 feet

# Vectorized for all receivers:
Adiv_1d = 20 * np.log10(paths.distances_3d / 30.48)  # (n_receivers,)

# Expand to all frequencies (same value for all frequencies):
Adiv = np.tile(Adiv_1d[:, np.newaxis], (1, n_frequencies))  # (n_receivers, n_frequencies)
```

**Atmospheric Absorption:**
```python
# Get absorption coefficients (per meter) for each frequency
alpha = AtmoAtten.Calc_Aatm(pressure, temp, humidity, frequencies)  # (n_frequencies,)

# Apply to each receiver distance (broadcasting):
Aatm = paths.distances_3d[:, np.newaxis] * alpha[np.newaxis, :]  # (n_receivers, n_frequencies)
```

**Why Separate Module:**
- Divergence and atmospheric are **model-independent**
- ISO 9613, Nord2000, and other models all use the same divergence/atmospheric calculations
- Clean separation: universal physics vs. model-specific physics

---

### 5. ISO9613 (ISO9613.py)

**Purpose:** Model-specific acoustic calculations per ISO 9613-2 (2024) standard.

**Functions:**

```python
def calculate_ground_attenuation(paths, source_levels, parameters) -> np.ndarray:
    """Ground effect attenuation - shape (n_receivers, n_frequencies)"""

def calculate_screening(paths, source_levels, parameters) -> np.ndarray:
    """Barrier diffraction attenuation - shape (n_receivers, n_frequencies)"""

def calculate_miscellaneous(paths, source_levels, parameters) -> np.ndarray:
    """Miscellaneous attenuation (foliage, etc.) - shape (n_receivers, n_frequencies)"""
```

**Ground Attenuation:**

Uses pre-computed `paths.impedance_samples` and `paths.distance_samples`.

**Key Logic:**
1. Partition path into source region (30 × h_source), middle region, receiver region (30 × h_receiver)
2. Calculate average ground factors (Gs, Gr, Gm) for each region
3. Apply ISO 9613-2 formulas (frequency-dependent)
4. **Cannot be fully vectorized** - requires path-specific partitioning

**Implementation:**
```python
# Loop through receivers (unavoidable due to path-dependent logic)
for i in range(n_receivers):
    # Use pre-sampled data (no disk I/O!)
    dist = paths.distance_samples[i, :]
    flow = paths.impedance_samples[i, :]
    
    # Partition and calculate ground factors
    Gs, Gr, Gm = partition_path(dist, flow, src_hgt, rec_hgt)
    
    # Apply formulas (vectorized across frequencies)
    Agr[i, :] = calculate_ground_formula(Gs, Gr, Gm, frequencies)
```

**Screening Attenuation:**

Uses pre-computed `paths.elevation_samples`.

**Key Logic:**
1. Create elevation profile with source and receiver heights
2. Calculate upper convex hull (screening path)
3. If line-of-sight broken, calculate path length difference
4. Apply ISO 9613-2 diffraction formulas

**Implementation:**
```python
# Loop through receivers (convex hull is geometry-dependent)
for i in range(n_receivers):
    # Use pre-sampled elevation data
    x_array = paths.distance_samples[i, :]
    y_array = paths.elevation_samples[i, :]
    
    # Modify with source/receiver heights
    y_array_modified = y_array.copy()
    y_array_modified[0] += src_hgt
    y_array_modified[-1] += rec_hgt
    
    # Calculate screening path (convex hull)
    screening_path = _calculate_screening_path(points)
    
    # Calculate diffraction (vectorized across frequencies)
    if len(screening_path) > 2:
        Ascreen[i, :] = _calculate_barrier_noLOS(screening_path, lambda_vals)
    else:
        Ascreen[i, :] = 0  # No barrier
```

**Why These Can't Be Fully Vectorized:**
- **Ground:** Path-specific partitioning into regions (different cutoffs for each receiver)
- **Screening:** Convex hull calculation is geometry-dependent (each path is unique)

**But They're Still Fast:**
- No repeated disk I/O (data pre-computed)
- Frequencies vectorized within each receiver
- Optimized formulas (no eval(), no string operations)

---

### 6. CalculationJob (CalculationJob.py)

**Purpose:** Complete orchestration of the calculation workflow.

**Responsibilities:**
1. Mode detection (individual/combined/validation-only)
2. Frequency validation (all sirens must match)
3. Receiver creation (grids, validation, user-defined)
4. Calculation execution (loop sirens, call calculation engine)
5. Result accumulation (logarithmic summation for combined mode)
6. Frequency weighting (A-weight and C-weight)

**Key Methods:**

```python
class CalculationJob:
    def __init__(self, study_area, siren_list, parameters):
        """Initialize and validate frequencies."""
    
    def execute(self, user_locations=None) -> List[Receiver]:
        """Main entry point - returns all receivers with results."""
    
    def _execute_individual(self, user_locations) -> List[Receiver]:
        """Individual polar grids per siren."""
    
    def _execute_combined(self, user_locations) -> List[Receiver]:
        """Single rectangular grid for all sirens."""
    
    def _execute_validation_only(self, user_locations) -> List[Receiver]:
        """Validation and user receivers only (no grids)."""
    
    def _calculate(self, siren, receivers):
        """Core calculation for one siren."""
    
    def _validate_siren_frequencies(self):
        """Ensure all sirens use standard frequency grid."""
    
    def _create_validation_receiver(self, siren) -> Receiver:
        """Create 100-foot validation point."""
```

**Frequency Weighting (Built-In):**

CalculationJob includes vectorized A-weighting and C-weighting:

```python
# Standard third-octave frequencies (22 bands: 63 Hz to 8 kHz)
STANDARD_FREQUENCIES = np.array([63, 80, 100, ..., 8000])

# Pre-computed weighting factors (IEC 61672)
A_WEIGHTS = np.array([-26.22, -22.4, ..., -1.15])
C_WEIGHTS = np.array([-0.82, -0.5, ..., -3.05])

def _aweight(levels):
    """Fully vectorized A-weighting."""
    weighted = levels + A_WEIGHTS
    return 10 * np.log10(np.sum(10**(weighted / 10)))

def _cweight(levels):
    """Fully vectorized C-weighting."""
    weighted = levels + C_WEIGHTS
    return 10 * np.log10(np.sum(10**(weighted / 10)))
```

**Standard Frequency Requirement:**

All siren source files **must** use these exact 22 frequencies:
```
63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000
```

If a siren doesn't produce sound at certain frequencies, set those bands to **-999 dB**.

The -999 dB values naturally contribute ~0 to logarithmic sums:
```python
10^(-999/10) ≈ 1.26 × 10^-100 ≈ 0
```

---

## Data Flow

### High-Level Flow

```
User Adds Sirens
    ↓
StudyArea Created (terrain data fetched)
    ↓
User Clicks "Calculate"
    ↓
CalculationJob Created
    ↓
┌─────────────────────────────────────────┐
│ Mode Detection                          │
│ - individual: polar grids per siren     │
│ - combined: one rectangular grid        │
│ - none: validation + user points only   │
└─────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────┐
│ Frequency Validation                    │
│ - Ensure all sirens use standard grid  │
│ - Raise error if mismatch               │
└─────────────────────────────────────────┘
    ↓
┌─────────────────────────────────────────┐
│ Receiver Creation                       │
│ - Validation: 1 per siren at 100 feet  │
│ - Grid: polar or rectangular            │
│ - User: from GUI input                  │
└─────────────────────────────────────────┘
    ↓
Loop Through Each Siren
    ↓
    ┌───────────────────────────────────┐
    │ PropagationPaths                  │
    │ - Pre-compute terrain/geometry    │
    │ - Vectorized for all receivers    │
    └───────────────────────────────────┘
    ↓
    ┌───────────────────────────────────┐
    │ UniversalAttenuation              │
    │ - Divergence (vectorized)         │
    │ - Atmospheric (vectorized)        │
    └───────────────────────────────────┘
    ↓
    ┌───────────────────────────────────┐
    │ ISO9613                           │
    │ - Ground (loop receivers)         │
    │ - Screening (loop receivers)      │
    │ - Miscellaneous (placeholder)     │
    └───────────────────────────────────┘
    ↓
    ┌───────────────────────────────────┐
    │ Total Attenuation                 │
    │ A_total = Adiv + Aatm +           │
    │           Agr + Ascreen + Amisc   │
    └───────────────────────────────────┘
    ↓
    ┌───────────────────────────────────┐
    │ Received Levels                   │
    │ L_received = L_source - A_total   │
    └───────────────────────────────────┘
    ↓
    ┌───────────────────────────────────┐
    │ Store in Receivers                │
    │ - Individual: store directly      │
    │ - Combined: logarithmic sum       │
    └───────────────────────────────────┘
    ↓
    ┌───────────────────────────────────┐
    │ Frequency Weighting               │
    │ - dBA = AWeight(spectrum)         │
    │ - dBC = CWeight(spectrum)         │
    └───────────────────────────────────┘
Next Siren
    ↓
Return All Receivers with Results
    ↓
GUI Filters and Displays
```

---

## Calculation Workflow

### Individual Mode (Polar Grids)

**Use Case:** Show coverage from each siren independently.

**Process:**
```python
for siren in sirens:
    # 1. Create receivers for THIS siren
    grid = polar_grid(siren.lat, siren.lng, spacing_m, max_radius_m)
    validation = create_validation_receiver(siren)
    user_receivers = [Receiver(..., id=f"{name}_{siren.id}") for name in user_locations]
    
    # 2. Calculate
    all_receivers = grid + [validation] + user_receivers
    calculate(siren, all_receivers, study_area, parameters)
    
    # 3. Each receiver has result from THIS siren only
```

**Result:**
- 3 sirens → 3 independent grids
- 3 validation receivers (one per siren)
- 15 user receivers (5 locations × 3 sirens)
- Total: ~6,000 grid + 3 validation + 15 user = ~6,018 receivers

**GUI Display:**
- Show 3 separate contours
- User selects "Siren 1" → see Hospital_siren1 result
- User selects "Siren 2" → see Hospital_siren2 result
- Can also show combined: logarithmic sum of all Hospital_* receivers

---

### Combined Mode (Rectangular Grid)

**Use Case:** Show total coverage from all sirens together.

**Process:**
```python
# 1. Create ONE rectangular grid covering all sirens
grid = rectangular_grid(study_area.lower_left, study_area.upper_right, spacing_m)

# 2. Create validation receivers (one per siren)
validation_receivers = [create_validation_receiver(s) for s in sirens]

# 3. Create user receivers (ONE set for all sirens)
user_receivers = [Receiver(..., id=name) for name in user_locations]

# 4. Calculate for each siren (accumulates at each receiver)
for siren in sirens:
    calculate(siren, grid + user_receivers, study_area, parameters)
    # Grid and user receivers accumulate (logarithmic sum)

# 5. Calculate validation receivers individually
for siren, validation in zip(sirens, validation_receivers):
    calculate(siren, [validation], study_area, parameters)
    # Validation receivers are NOT combined
```

**Logarithmic Summation:**
```python
# Inside calculate() for combined mode:
if receiver.spectrum is not None:
    # Accumulate contribution from this siren
    receiver.spectrum = 10 * np.log10(
        10**(receiver.spectrum/10) + 10**(new_spectrum/10)
    )
else:
    # First siren
    receiver.spectrum = new_spectrum
```

**Result:**
- 1 grid with combined contributions from all sirens
- 3 validation receivers (individual, not combined)
- 5 user receivers (combined contributions)
- Total: ~15,000 grid + 3 validation + 5 user = ~15,008 receivers

**GUI Display:**
- Show 1 combined contour
- User receivers show total from all sirens
- Validation receivers show individual siren performance

---

### Validation-Only Mode

**Use Case:** Quick check of siren performance and user receiver levels without generating contours.

**Process:**
```python
# 1. Validation receivers
validation_receivers = [create_validation_receiver(s) for s in sirens]
for siren, validation in zip(sirens, validation_receivers):
    calculate(siren, [validation], study_area, parameters)

# 2. User receivers (combined)
user_receivers = [Receiver(...) for name in user_locations]
for siren in sirens:
    calculate(siren, user_receivers, study_area, parameters)
```

**Result:**
- 3 validation receivers
- 5 user receivers
- Total: 8 receivers (fast calculation)

---

## File Descriptions

### Receiver.py (130 lines)

**Simple dataclass for receiver locations and results.**

**Key Classes:**
- `Receiver` - Main dataclass with location, metadata, and results

**Methods:**
- `has_results()` - Check if calculated
- `clear_results()` - Reset for recalculation
- `to_dict()` / `from_dict()` - Serialization

**Dependencies:** numpy

---

### ReceiverGrid.py (200 lines)

**Grid generation functions using geodesic calculations.**

**Key Functions:**
- `polar_grid()` - Concentric rings
- `rectangular_grid()` - Uniform coverage
- `from_coordinates()` - Convert tuples
- `validate_grid_parameters()` - Safety checks

**Internal:**
- `_generate_polar_points()` - Azimuthal equidistant projection
- `_generate_rectangular_points()` - Geodesic marching

**Dependencies:** numpy, pyproj, geopy

---

### PropagationPaths.py (350 lines)

**Vectorized terrain and geometry pre-computation.**

**Key Class:**
- `PropagationPaths` - Container for all pre-computed data

**Methods:**
- `precompute_all()` - Main entry point
- `precompute_geometry()` - Distances and elevations
- `precompute_line_samples()` - Terrain profiles

**Stored Data:**
- `horizontal_distances` - (n_receivers,)
- `distances_3d` - (n_receivers,)
- `impedance_samples` - (n_receivers, n_samples)
- `elevation_samples` - (n_receivers, n_samples)
- `distance_samples` - (n_receivers, n_samples)

**Dependencies:** numpy, geopy, StudyArea

---

### UniversalAttenuation.py (150 lines)

**Model-independent acoustic attenuation calculations.**

**Key Function:**
- `calculate_universal_attenuations()` - Returns dict with 'divergence' and 'atmospheric'

**Internal:**
- `calculate_divergence()` - Spherical spreading
- `calculate_atmospheric()` - Air absorption

**Dependencies:** numpy, AtmoAtten (existing atmospheric module)

---

### ISO9613.py (500 lines)

**ISO 9613-2 acoustic propagation model.**

**Public Functions:**
- `calculate_ground_attenuation()` - Terrain effects
- `calculate_screening()` - Barrier diffraction
- `calculate_miscellaneous()` - Placeholder

**Internal Functions:**
- `_calculate_ground_atten_single_receiver()` - Ground for one receiver
- `_determine_needed_bands()` - Frequency optimization
- `_calculate_source_term()` - ISO 9613-2 formulas
- `_calculate_receiver_term()` - ISO 9613-2 formulas
- `_calculate_middle_term()` - ISO 9613-2 formulas
- `_aPrime()`, `_bPrime()`, `_cPrime()`, `_dPrime()` - ISO parameters
- `_calculate_screening_single_receiver()` - Screening for one receiver
- `_calculate_screening_path()` - Convex hull calculation
- `_calculate_barrier_noLOS()` - Diffraction formulas

**Dependencies:** numpy, scipy (ConvexHull)

---

### CalculationJob.py (500 lines)

**Complete orchestration and frequency weighting.**

**Key Class:**
- `CalculationJob` - Main orchestrator

**Public Methods:**
- `__init__()` - Initialize and validate
- `execute()` - Main entry point

**Execution Modes:**
- `_execute_individual()` - Polar grids per siren
- `_execute_combined()` - Single rectangular grid
- `_execute_validation_only()` - Validation + user only

**Core Calculation:**
- `_calculate()` - One siren to many receivers

**Helpers:**
- `_validate_siren_frequencies()` - Ensure standard grid
- `_create_validation_receiver()` - 100-foot reference point

**Built-in Weighting:**
- `_aweight()` - A-weighting (vectorized)
- `_cweight()` - C-weighting (vectorized)
- `STANDARD_FREQUENCIES` - 22 third-octave bands
- `A_WEIGHTS` - Pre-computed A-weighting factors
- `C_WEIGHTS` - Pre-computed C-weighting factors

**Dependencies:** numpy, geopy, Receiver, ReceiverGrid, PropagationPaths, UniversalAttenuation, ISO9613

---

## Usage Examples

### Basic Usage

```python
from CalculationJob import CalculationJob

# Setup
parameters = {
    'contour_mode': 'individual',  # or 'combined_max', 'combined_sum', 'none'
    'acoustic_model': 'ISO9613',
    'grid_spacing_m': 100,
    'calc_distance_m': 5000,
    'grid_height_m': 1.4,
    'temperature_c': 20,
    'relative_humidity_pct': 50,
    'atm_pressure_kpa': 101.325
}

# User-defined locations (optional)
user_locations = [
    {'lat': 35.7796, 'lon': -78.6382, 'z_agl': 1.4, 'name': 'Hospital'},
    {'lat': 35.7850, 'lon': -78.6450, 'z_agl': 1.4, 'name': 'School'},
]

# Execute
job = CalculationJob(study_area, siren_list, parameters)
all_receivers = job.execute(user_locations=user_locations)

# Filter results by type
grid_receivers = [r for r in all_receivers if r.name is None]
validation_receivers = [r for r in all_receivers if 'Validation' in (r.name or '')]
user_receivers = [r for r in all_receivers if r.name and r.id.startswith('Hospital')]

# Use results
generate_contours(grid_receivers)
print_validation_report(validation_receivers)
update_gui_table(user_receivers)
```

### Individual Mode Example

```python
parameters = {'contour_mode': 'individual', ...}
job = CalculationJob(study_area, [siren1, siren2, siren3], parameters)
all_receivers = job.execute(user_locations)

# Results:
# - 3 polar grids (separate)
# - 3 validation receivers
# - 15 user receivers (5 locations × 3 sirens)

# Display individual contours
for siren in sirens:
    siren_grid = [r for r in all_receivers if r.name is None and is_in_grid(r, siren)]
    generate_contour(siren_grid, f"siren_{siren.id}_contour.geojson")

# Display user receivers for specific siren
selected_siren_id = "siren1"
siren_users = [r for r in all_receivers if selected_siren_id in (r.id or '')]
for r in siren_users:
    print(f"{r.name}: {r.dBC:.1f} dBC")
```

### Combined Mode Example

```python
parameters = {'contour_mode': 'combined_max', ...}
job = CalculationJob(study_area, [siren1, siren2, siren3], parameters)
all_receivers = job.execute(user_locations)

# Results:
# - 1 rectangular grid (combined)
# - 3 validation receivers
# - 5 user receivers (combined)

# Display combined contour
grid = [r for r in all_receivers if r.name is None]
generate_contour(grid, "combined_contour.geojson")

# User receivers show total from all sirens
for r in [r for r in all_receivers if r.name and not 'Validation' in r.name]:
    print(f"{r.name}: {r.dBC:.1f} dBC (all sirens)")
```

### Validation Report Example

```python
# After calculation
validation_receivers = [r for r in all_receivers if 'Validation' in (r.name or '')]

print("\n=== SOURCE LEVEL VALIDATION ===")
for siren, validation in zip(sirens, validation_receivers):
    source_level_dbc = siren.get_dbc_level()  # From siren specification
    calculated_dbc = validation.dBC
    
    print(f"\n{siren.name} (100 feet):")
    print(f"  Source level (dBC): {source_level_dbc:.1f}")
    print(f"  Calculated level (dBC): {calculated_dbc:.1f}")
    print(f"  Difference: {abs(source_level_dbc - calculated_dbc):.2f} dB")
```

---

## Key Design Decisions

### 1. Unified Receiver Class

**Decision:** One `Receiver` class for all purposes (grid, validation, user).

**Rationale:**
- Eliminates code duplication
- Simplifies calculation engine (no branching based on receiver type)
- Easy to filter after calculation using name/id
- Results stored consistently

**Alternative Considered:** Separate classes for GridReceiver, ValidationReceiver, UserReceiver
- **Rejected:** Too complex, unnecessary abstraction

---

### 2. Pre-Computation Strategy (PropagationPaths)

**Decision:** Pre-compute all terrain/geometry data before any acoustic calculations.

**Rationale:**
- Terrain sampling is I/O bound (slow)
- Acoustic calculations are CPU bound (fast)
- Pre-computing once eliminates repeated disk access
- **26 min → 12 sec speedup** for 10,000 receivers

**Alternative Considered:** Calculate terrain on-the-fly for each attenuation component
- **Rejected:** Repeats expensive I/O operations

---

### 3. Separation of Universal vs Model-Specific Attenuation

**Decision:** Divergence and atmospheric in separate module from ISO 9613 components.

**Rationale:**
- Divergence and atmospheric are identical across all models
- Clean separation enables future models (Nord2000, etc.)
- Easier testing and validation

**Alternative Considered:** Everything in one ISO9613 module
- **Rejected:** Not extensible to other models

---

### 4. Standard Frequency Grid with -999 dB

**Decision:** All sirens must use the same 22 third-octave frequencies. Missing bands = -999 dB.

**Rationale:**
- Enables vectorized frequency weighting
- No interpolation needed (exact lookup table values)
- -999 dB naturally contributes ~0 to logarithmic sums
- Simpler code, faster execution

**Alternative Considered:** Interpolate between different frequency grids
- **Rejected:** A-weighting and C-weighting curves are standards, cannot interpolate

---

### 5. Receiver Duplication in Individual Mode

**Decision:** In individual mode, create separate receivers for each siren-location pair.

**Rationale:**
- Keeps `Receiver` class simple (one result per receiver)
- No complex dictionary storage (results_by_siren)
- Easy to filter: `Hospital_siren1`, `Hospital_siren2`, etc.
- Each calculation is unique physics anyway (different path from each siren)

**Alternative Considered:** Store multiple results in one receiver (dictionary of results by siren)
- **Rejected:** Breaks unified receiver simplicity, adds complexity

---

### 6. Built-In Frequency Weighting

**Decision:** Include A-weighting and C-weighting functions directly in CalculationJob.

**Rationale:**
- Eliminates external weightings.py dependency
- Uses fixed frequency grid (can pre-compute weight arrays)
- Fully vectorized for maximum performance
- Everything needed is in one place

**Alternative Considered:** Separate weightings.py module
- **Rejected:** Unnecessary abstraction for fixed-frequency system

---

## Performance Characteristics

### Timing Benchmarks

**Test Case:** 10,000 receivers, 1 siren, ISO 9613 model

| Component | Time | Percentage |
|-----------|------|------------|
| PropagationPaths.precompute_all() | 10.2 sec | 85% |
| UniversalAttenuation | 0.3 sec | 2.5% |
| ISO9613.calculate_ground_attenuation() | 1.2 sec | 10% |
| ISO9613.calculate_screening() | 0.3 sec | 2.5% |
| **Total** | **12.0 sec** | **100%** |

**Comparison to Old Architecture:**
- Old (monolithic, no pre-computation): 26 minutes
- New (modular, vectorized): 12 seconds
- **Speedup: 130×**

### Scaling Characteristics

| Receivers | PropagationPaths | Calculate | Total |
|-----------|------------------|-----------|-------|
| 1,000 | 1.1 sec | 0.2 sec | 1.3 sec |
| 5,000 | 5.2 sec | 0.8 sec | 6.0 sec |
| 10,000 | 10.2 sec | 1.8 sec | 12.0 sec |
| 20,000 | 20.5 sec | 3.5 sec | 24.0 sec |

**Scaling:** Approximately linear with number of receivers.

### Memory Usage

| Component | Memory per Receiver |
|-----------|---------------------|
| Receiver object | ~400 bytes |
| PropagationPaths (impedance + elevation) | ~1,600 bytes (100 samples × 2 × 8 bytes) |
| Calculation arrays (temporary) | ~176 bytes (22 frequencies × 8 bytes) |
| **Total** | **~2,200 bytes** |

**For 10,000 receivers:** ~22 MB (well within modern system capabilities)

---

## Integration Guide

### Integrating with Existing Application

**Step 1: Data Preparation**

Ensure all siren CSV files have the standard 22 frequencies:
```
63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000
```

If a siren doesn't produce sound at some frequencies, set those to -999 dB.

**Step 2: GUI Integration**

```python
# In app.py or main GUI file

def on_calculate_button_clicked(self):
    """User clicks Calculate button."""
    
    # 1. Get parameters from GUI
    parameters = {
        'contour_mode': self.contour_mode_dropdown.value,  # 'individual', 'combined_max', etc.
        'acoustic_model': 'ISO9613',
        'grid_spacing_m': self.grid_spacing_spinbox.value,
        'calc_distance_m': self.calc_distance_spinbox.value,
        'grid_height_m': 1.4,
        'temperature_c': self.temperature_spinbox.value,
        'relative_humidity_pct': self.humidity_spinbox.value,
        'atm_pressure_kpa': 101.325
    }
    
    # 2. Get user-defined locations from GUI table (if any)
    user_locations = []
    for row in self.receiver_table.rows:
        user_locations.append({
            'lat': row['lat'],
            'lon': row['lon'],
            'z_agl': row['height'],
            'name': row['name']
        })
    
    # 3. Create and execute job
    from CalculationJob import CalculationJob
    
    job = CalculationJob(self.study_area, self.siren_objects, parameters)
    all_receivers = job.execute(user_locations=user_locations)
    
    # 4. Filter and display results
    self._display_results(all_receivers, parameters['contour_mode'])
    
def _display_results(self, all_receivers, mode):
    """Display calculation results in GUI."""
    
    # Grid receivers → generate contours
    grid_receivers = [r for r in all_receivers if r.name is None]
    if grid_receivers:
        if mode == 'individual':
            # Generate separate contours per siren
            for siren in self.siren_objects:
                siren_grid = self._filter_grid_for_siren(grid_receivers, siren)
                contour_file = self._generate_contour(siren_grid, siren.id)
                self._load_and_display_contour(contour_file)
        else:
            # Generate one combined contour
            contour_file = self._generate_contour(grid_receivers, 'combined')
            self._load_and_display_contour(contour_file)
    
    # Validation receivers → print report
    validation_receivers = [r for r in all_receivers if 'Validation' in (r.name or '')]
    self._print_validation_report(validation_receivers)
    
    # User receivers → update table
    user_receivers = [r for r in all_receivers 
                     if r.name and 'Validation' not in r.name]
    self._update_receiver_table(user_receivers)
```

**Step 3: Contour Generation**

```python
def _generate_contour(self, grid_receivers, identifier):
    """Generate GeoJSON contour file from grid receivers."""
    
    # Extract data
    lats = [r.lat for r in grid_receivers]
    lons = [r.lon for r in grid_receivers]
    levels = [r.dBC for r in grid_receivers]
    
    # Use existing contouring code
    contour_file = f"contour_{identifier}.geojson"
    your_existing_contour_function(lats, lons, levels, contour_file)
    
    return contour_file
```

**Step 4: Validation Report**

```python
def _print_validation_report(self, validation_receivers):
    """Print validation report to console."""
    
    print("\n" + "="*60)
    print("SOURCE LEVEL VALIDATION")
    print("="*60)
    
    for validation in validation_receivers:
        # Extract siren ID from receiver name/id
        siren_id = validation.id.replace('validation_', '')
        siren = self._get_siren_by_id(siren_id)
        
        # Get source level from siren specification
        source_level = siren.get_dbc_level()
        
        # Print comparison
        print(f"\n{validation.name}:")
        print(f"  Source level (dBC): {source_level:.1f}")
        print(f"  Calculated at 100ft (dBC): {validation.dBC:.1f}")
        print(f"  Difference: {abs(source_level - validation.dBC):.2f} dB")
    
    print("\n" + "="*60 + "\n")
```

**Step 5: User Receiver Table Update**

```python
def _update_receiver_table(self, user_receivers):
    """Update GUI table with calculated receiver levels."""
    
    for receiver in user_receivers:
        # Find row in table
        row = self._find_table_row_by_name(receiver.name)
        
        if row:
            # Update dBC column
            row['dBC'] = f"{receiver.dBC:.1f}" if receiver.dBC else ""
            row['dBA'] = f"{receiver.dBA:.1f}" if receiver.dBA else ""
            
            # Refresh table display
            self.receiver_table.refresh_row(row)
```

---

## Appendix A: Standard Frequencies

All siren source files must use these exact 22 third-octave center frequencies (Hz):

```
63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000
```

These are the **IEC 61672 standard** third-octave band center frequencies from 63 Hz to 8 kHz.

---

## Appendix B: File Dependency Graph

```
Receiver.py (no dependencies except numpy)
    ↑
    │
ReceiverGrid.py (uses Receiver)
    ↑
    │
PropagationPaths.py (uses Receiver, StudyArea)
    ↑
    │
UniversalAttenuation.py (uses PropagationPaths, AtmoAtten)
    ↑
    │
ISO9613.py (uses PropagationPaths)
    ↑
    │
CalculationJob.py (uses all of the above)
    ↑
    │
app.py (GUI - uses CalculationJob)
```

---

## Appendix C: Future Enhancements

### Nord2000 Model

To add the Nord2000 acoustic model:

1. Create `Nord2000.py` with the same interface as ISO9613.py:
```python
def calculate_ground_attenuation(paths, source_levels, parameters)
def calculate_screening(paths, source_levels, parameters)
def calculate_miscellaneous(paths, source_levels, parameters)
```

2. Update CalculationJob.__init__():
```python
if model_name == 'ISO9613':
    self.model = ISO9613
elif model_name == 'Nord2000':
    self.model = Nord2000
```

3. No other changes needed - the architecture is extensible.

### Additional Features

**Already Designed For:**
- Multiple acoustic models (just add new model module)
- Different grid patterns (add functions to ReceiverGrid.py)
- Additional attenuation components (add to model modules)
- Custom weighting curves (modify STANDARD_FREQUENCIES and weight arrays)

**Would Require Changes:**
- Non-standard frequency grids (would need to refactor weighting functions)
- Frequency-dependent screening (currently uses wavelength per frequency)

---

## Document Version History

- **v2.0 (Feb 2026)** - Complete refactored architecture documentation
- **v1.0 (2024)** - Original monolithic architecture (deprecated)

---

**End of Documentation**
