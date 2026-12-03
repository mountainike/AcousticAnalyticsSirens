/**
 * Builds a CSS "teardrop" pin shape (a rounded square rotated -45deg, with
 * a small circular glyph dot) - MapLibre has no built-in PinElement
 * equivalent, so this replaces google.maps.marker.PinElement.
 * @param {string} backgroundColor
 * @param {string} borderColor
 * @param {number} scale
 * @returns {HTMLElement}
 */
function createPinElement(backgroundColor, borderColor, scale = 1.0) {
    const size = 24 * scale;
    const pin = document.createElement('div');
    pin.style.width = `${size}px`;
    pin.style.height = `${size}px`;
    pin.style.borderRadius = '50% 50% 50% 0';
    pin.style.background = backgroundColor;
    pin.style.border = `2px solid ${borderColor}`;
    pin.style.boxSizing = 'border-box';
    pin.style.transform = 'rotate(-45deg)';
    pin.style.position = 'relative';

    // White glyph dot, counter-rotated so it stays a circle, not an ellipse
    const glyph = document.createElement('div');
    glyph.style.position = 'absolute';
    glyph.style.top = '50%';
    glyph.style.left = '50%';
    glyph.style.width = `${size * 0.35}px`;
    glyph.style.height = `${size * 0.35}px`;
    glyph.style.background = '#FFFFFF';
    glyph.style.borderRadius = '50%';
    glyph.style.transform = 'translate(-50%, -50%) rotate(45deg)';
    pin.appendChild(glyph);

    return pin;
}

/**
 * Wraps a pin element with a persistent text label above it, for use as a
 * maplibregl.Marker's element. The label goes ABOVE the pin (not below)
 * deliberately: the Marker is created with `anchor: 'bottom'`, so the
 * pin's own bottom tip needs to stay at the container's bottom edge for
 * the marker to still point at the true coordinate - putting the label
 * below would shift the visual tip away from that anchor.
 *
 * If `existingContainer` is given, rebuilds into that element in place
 * instead of creating a new one - MapLibre's Marker element is fixed at
 * construction time (unlike AdvancedMarkerElement's `.content`, which
 * could be freely reassigned), so restyling an active/renamed marker
 * means mutating its existing element's children, not swapping the
 * element out. Since the element itself never changes, listeners
 * attached to it (attachMarkerListeners) never need reattaching either.
 * @param {HTMLElement} pinElement
 * @param {string} labelText
 * @param {HTMLElement} [existingContainer] - rebuild into this element instead of creating a new one
 * @returns {HTMLElement} A container combining the label and pin content
 */
function createLabeledMarkerContent(pinElement, labelText, existingContainer = null) {
    const container = existingContainer || document.createElement('div');
    while (container.firstChild) {
        container.removeChild(container.firstChild);
    }
    container.style.display = 'flex';
    container.style.flexDirection = 'column';
    container.style.alignItems = 'center';

    const label = document.createElement('div');
    label.textContent = labelText || '';
    label.style.cssText =
        'background: rgba(255,255,255,0.92); padding: 1px 5px; border-radius: 3px; ' +
        'font-size: 12px; font-weight: 600; white-space: nowrap; ' +
        'box-shadow: 0 1px 3px rgba(0,0,0,0.4); margin-bottom: 2px; ' +
        'font-family: Roboto, Arial, sans-serif; color: #222; pointer-events: none;';

    container.appendChild(label);       // label on top
    container.appendChild(pinElement);  // pin below - its tip stays the anchor point

    return container;
}

/**
 * Creates (or, given existingContainer, restyles in place) a custom marker
 * element with proper styling for active/inactive states, labeled with the
 * siren's name above the pin.
 * @param {boolean} isActive - Whether this marker should be styled as active
 * @param {string} name - Siren name to show as a label above the pin
 * @param {HTMLElement} [existingContainer] - rebuild into this element instead of creating a new one
 * @returns {HTMLElement} The marker content element
 */
function createMarkerContent(isActive = false, name = '', existingContainer = null) {
    const pinElement = createPinElement(
        isActive ? '#4A90E2' : '#FF0000',   // Blue when active, red when inactive
        isActive ? '#2E5C8A' : '#CC0000',   // Darker border
        isActive ? 1.3 : 1.0                // Larger when active
    );

    // Add glow effect for active markers
    if (isActive) {
        pinElement.style.filter = 'drop-shadow(0 0 12px rgba(74, 144, 226, 0.8))';
    }

    pinElement.style.cursor = 'pointer';

    return createLabeledMarkerContent(pinElement, name, existingContainer);
}

let map;
let mapStyleLoaded = false; // Set true on the map's 'load' event - addSource/addLayer calls must wait for this
let sirenMarkers = []; // Stores maplibregl.Marker objects
let analysisPointMarkers = []; // Stores maplibregl.Marker objects for user analysis points
let pyqtBridge = null; // Python communication bridge object (QWebChannel)
let activeSirenId = null; // ID of the currently selected/active siren
let activeAnalysisPointId = null; // ID of the currently selected/active analysis point
let pendingMoveMarker = null; // The marker (siren or analysis point) currently in "Move" mode awaiting a drag, or null - see beginPendingMove/cancelPendingMove
let lastLevelRequestTime = 0; // Throttle state for the hover dBA/dBC readout - see initMap()'s mousemove handler
const LEVEL_REQUEST_THROTTLE_MS = 150;
window.gisLayers = {}; // GIS Upload tab's persistent layers: id -> {type:'flat', polygon, infoWindow} or {type:'contour', dataLayers}. Independent of contourLayers/clearContours() below.

// Constants used for siren categorization in the properties dialog
let SIREN_TYPES = ['Type A', 'Type B', 'Type C', 'Type D']; // Default fallback

// MapTiler free-tier key, injected by app.py's _load_html_content_from_file_system()
// (config.MAPTILER_API_KEY is the source of truth - see config.py).
const MAPTILER_API_KEY = '<<<MAPTILER_KEY_PLACEHOLDER>>>';

const MAPTILER_STYLES = {
    'roadmap': `https://api.maptiler.com/maps/streets-v2/style.json?key=${MAPTILER_API_KEY}`,
    'satellite': `https://api.maptiler.com/maps/satellite/style.json?key=${MAPTILER_API_KEY}`,
    'terrain': `https://api.maptiler.com/maps/outdoor-v2/style.json?key=${MAPTILER_API_KEY}`
};

// --- 1. INITIALIZATION & COMMUNICATION SETUP ---

/**
 * Initializes the map. Called once, directly, at the end of this script
 * (MapLibre has no script-load callback query param the way Google Maps'
 * script tag did).
 */
function initMap() {
    console.log("Map initialization started.");

    // Asheville, NC coordinates (the default center)
    const center = { lat: 35.595, lng: -82.551 };

    map = new maplibregl.Map({
        container: 'map',
        style: MAPTILER_STYLES['roadmap'],
        center: [center.lng, center.lat],  // MapLibre uses [lng, lat] order, not {lat, lng}
        zoom: 12
    });

    map.on('load', () => {
        mapStyleLoaded = true;
        console.log("Map style loaded.");
    });

    // Add mousemove listener to update coordinates display
    map.on('mousemove', (e) => {
        const lat = e.lngLat.lat.toFixed(6);
        const lng = e.lngLat.lng.toFixed(6);
        document.getElementById('coordinates-display').textContent = `Lat: ${lat}, Lng: ${lng}`;

        // Ask Python for the last calculation's dBA/dBC at this point
        // (lower-left readout) - throttled so a fast mouse doesn't flood
        // the QWebChannel bridge with a call on every single pixel moved.
        const now = Date.now();
        if (pyqtBridge && now - lastLevelRequestTime >= LEVEL_REQUEST_THROTTLE_MS) {
            lastLevelRequestTime = now;
            pyqtBridge.requestLevelAtPoint(e.lngLat.lat, e.lngLat.lng, activeSirenId || '');
        }
    });

    // Reset the level readout immediately when the cursor leaves the map,
    // rather than leaving the last hovered value showing.
    document.getElementById('map').addEventListener('mouseleave', () => {
        updateHoverReadout('---', '---');
    });

    // A click on the map background (not a marker - marker 'click'
    // listeners stopPropagation() so this never fires for those) abandons
    // any pending "Move Siren"/"Move Analysis Point" that wasn't followed
    // through with an actual drag.
    map.on('click', () => cancelPendingMove());

    // Setup communication channel after map is initialized
    setupWebChannel();

    // Setup initial event listener for placing a new siren
    map.on('contextmenu', handleMapRightClick);

    setupLocationSearch();
}

/**
 * Switches the map's base layer/style.
 * @param {string} typeId - One of 'roadmap', 'satellite', or 'terrain'
 *
 * NOTE: unlike Google Maps' setMapTypeId() (which only swaps tile imagery),
 * MapLibre's setStyle() replaces the ENTIRE style - this wipes any
 * GeoJSON sources/layers added for contours/FEMA/EPZ/GIS layers (markers
 * are unaffected, since they're plain DOM overlays, not part of the
 * style). Re-adding those after a style switch is not yet handled here -
 * tracked for the contour-rendering sub-phase.
 */
function setBaseMapType(typeId) {
    if (!map) {
        console.error("Map not initialized");
        return;
    }
    const styleUrl = MAPTILER_STYLES[typeId] || MAPTILER_STYLES['roadmap'];
    mapStyleLoaded = false;
    map.setStyle(styleUrl);
    map.once('styledata', () => { mapStyleLoaded = true; });
    console.log("Base map switched to:", typeId);
}

/**
 * Updates the lower-left dBA/dBC readout. Called by Python
 * (_get_level_at_point) in response to requestLevelAtPoint - dBA/dBC
 * arrive as already-formatted strings ("62.3" or "---").
 */
function updateHoverReadout(dBA, dBC) {
    const el = document.getElementById('level-display');
    if (el) {
        el.textContent = `dBA: ${dBA}, dBC: ${dBC}`;
    }
}

/**
 * Wires up the location search box: Enter key triggers a search.
 */
function setupLocationSearch() {
    const input = document.getElementById('location-search-box');
    if (!input) {
        console.error("Location search box not found in DOM");
        return;
    }
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            performLocationSearch(input.value);
        }
    });
}

/**
 * Moves the map to a searched location. Tries lat/lon coordinates first
 * (e.g. "35.595, -82.551"), then falls back to Nominatim (OpenStreetMap's
 * free geocoder) for addresses, place names, and regions (e.g. "Puerto Rico").
 * @param {string} query - The raw search box text
 */
async function performLocationSearch(query) {
    const input = document.getElementById('location-search-box');
    query = (query || '').trim();
    if (!query) {
        return;
    }

    input.classList.remove('search-error');

    // Try lat/lon coordinates first: "35.595, -82.551" or "35.595 -82.551"
    const coordMatch = query.match(/^\s*(-?\d+(\.\d+)?)\s*[,\s]\s*(-?\d+(\.\d+)?)\s*$/);
    if (coordMatch) {
        const lat = parseFloat(coordMatch[1]);
        const lng = parseFloat(coordMatch[3]);
        if (lat >= -90 && lat <= 90 && lng >= -180 && lng <= 180) {
            map.setCenter({ lat: lat, lng: lng });
            map.setZoom(14);
            console.log(`Search: moved to coordinates ${lat}, ${lng}`);
            return;
        }
    }

    // Fall back to Nominatim text search for addresses/place names/regions.
    // Note: Nominatim's usage policy asks for an identifying User-Agent, but
    // browsers disallow scripts from setting that header on fetch() - not
    // fixable from here. At this app's scale (occasional searches, a few
    // users) this is a low-risk, pragmatic tradeoff, not a guaranteed-
    // compliant setup.
    try {
        const url = `https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&q=${encodeURIComponent(query)}`;
        const response = await fetch(url, { headers: { 'Accept': 'application/json' } });

        if (!response.ok) {
            throw new Error(`Nominatim request failed: ${response.status}`);
        }

        const results = await response.json();

        if (!results || results.length === 0) {
            console.warn('Search: no results found for', query);
            input.classList.add('search-error');
            return;
        }

        const result = results[0];
        if (result.boundingbox && result.boundingbox.length === 4) {
            // Nominatim boundingbox order is [south, north, west, east]
            const [south, north, west, east] = result.boundingbox.map(parseFloat);
            map.fitBounds([[west, south], [east, north]], { padding: 40 });
        } else {
            map.setCenter({ lat: parseFloat(result.lat), lng: parseFloat(result.lon) });
            map.setZoom(14);
        }
        console.log(`Search: moved to "${result.display_name}" for query "${query}"`);
    } catch (e) {
        console.error('Search failed:', e);
        input.classList.add('search-error');
    }
}

/**
 * Receives the actual loaded siren types from Python.
 * Called by Python after the page loads.
 */
function setSirenTypes(sirenTypesJson) {
    try {
        const types = JSON.parse(sirenTypesJson);
        if (types && types.length > 0) {
            SIREN_TYPES = types;
            console.log('Siren types loaded from Python:', SIREN_TYPES);
        }
    } catch (e) {
        console.error('Error parsing siren types:', e);
    }
}

/**
 * Sets up the QWebChannel communication link to Python.
 * Must be called after the map is created.
 */
function setupWebChannel() {
    // Check if QWebChannel is available (it should be, via the HTML script tag)
    if (typeof QWebChannel === 'undefined') {
        console.error("QWebChannel is not defined. Cannot establish communication bridge.");
        return;
    }

    new QWebChannel(qt.webChannelTransport, function(channel) {
        // Expose the Python object 'pyqtBridge' to JavaScript
        pyqtBridge = channel.objects.pyqtBridge;
        
        if (pyqtBridge) {
            console.log("QWebChannel connected. Python bridge active.");

            // 1. Tell Python the map is ready (enables GUI controls)
            pyqtBridge.mapReady();
            
            // 2. Connect Python signals to JavaScript functions (e.g., Python telling JS to update)
            // (No direct connection needed here yet, but the bridge is established)
        } else {
            console.error("PyQt Bridge not found on channel.");
        }
    });
}

// --- 2. MAP LISTENERS AND CONTEXT MENU ---
/**
 * Handles a right-click anywhere on the map to show the context menu.
 */
function handleMapRightClick(e) {
    if (!pyqtBridge) {
        console.error("Communication bridge not ready.");
        return;
    }
    console.log("DEBUG JS: Map Right Click. Generating Menu.");

    const lat = e.lngLat.lat;
    const lng = e.lngLat.lng;

    // Viewport coordinates - e.originalEvent is the underlying native MouseEvent
    const clientX = e.originalEvent.clientX;
    const clientY = e.originalEvent.clientY;

    // Define menu options
    const menuItems = [
        { text: "Add New Siren", action: "addSiren" },
        { text: "Add Analysis Point", action: "addAnalysisPoint" }
    ];

    // Send the new coordinates to Python
    pyqtBridge.showContextMenu(JSON.stringify(menuItems), lat, lng, "map", clientX, clientY);
}

/**
 * Attaches event listeners to a marker for right-click context menu and dragging.
 */
function attachMarkerListeners(marker) {
    // Get the marker's DOM element (the custom content we created)
    const markerElement = marker.getElement();

    console.log(`attachMarkerListeners called for marker ${marker.id}, content exists: ${!!markerElement}`);

    if (markerElement) {
        // Left-click to select/activate the siren
        markerElement.addEventListener('click', function(e) {
            console.log(`>>> CLICK EVENT FIRED for marker ${marker.id}`);
            e.stopPropagation(); // Prevent map click
            e.preventDefault(); // Prevent default behavior
            setActiveSiren(marker.id);
        });

        // Attach context menu event to the DOM element
        markerElement.addEventListener('contextmenu', function(e) {
            console.log(`>>> CONTEXTMENU EVENT FIRED for marker ${marker.id}`);
            e.preventDefault(); // Prevent browser's default context menu
            e.stopPropagation(); // Prevent event from bubbling to map
            e.stopImmediatePropagation(); // Stop all propagation immediately

            handleMarkerRightClick.call(marker, e);
            return false; // Extra safety to prevent propagation
        });

        // NOTE: the old Google Maps version had mousedown/mouseup listeners
        // here that called stopPropagation() to keep clicks from falling
        // through to the map underneath. Removed for MapLibre: confirmed
        // via live testing that with those listeners in place,
        // setDraggable(true) took effect (no errors, status text fires)
        // but no drag ever actually started - MapLibre's Marker almost
        // certainly relies on the mousedown bubbling up to the map
        // container to recognize a marker drag in the first place, and
        // stopPropagation() here was silently preventing that. MapLibre's
        // own draggable handling is documented to isolate marker drags
        // from map panning on its own, without needing this extra
        // stopPropagation() at all.

        console.log(`Attached listeners to marker: ${marker.id}`);
    } else {
        console.error(`Marker element not found for marker: ${marker.id}`);
    }

    // Listener for drag start/end events. MapLibre's marker.on() doesn't
    // pass a positioned event or bind `this` the way Google's addListener
    // did - explicit closures over `marker` replace both.
    marker.on('dragstart', () => handleDragStart(marker));
    marker.on('dragend', () => handleDragEnd(marker));
}

/**
 * Handles a right-click (contextmenu) on an existing marker to show the context menu.
 */
function handleMarkerRightClick(domEvent) {
    // 'this' refers to the marker (see the .call(marker, e) in attachMarkerListeners)
    const marker = this;
    const sirenId = marker.id;

    console.log(`Right-click detected on marker: ${sirenId}`);

    // Get screen coordinates from the DOM event
    const clientX = domEvent.clientX;
    const clientY = domEvent.clientY;

    // Define menu options for an existing siren
    const menuItems = [
        { text: "Move Siren", action: "moveSiren" },
        { text: "Remove Siren", action: "removeSiren" },
        { text: "Siren Properties", action: "editSirenProperties" }
    ];

    const { lat, lng } = marker.getLngLat();
    pyqtBridge.showContextMenu(
        JSON.stringify(menuItems),
        lat,
        lng,
        sirenId,
        clientX,
        clientY
    );
}

/**
 * Attaches event listeners to an analysis-point marker - mirrors
 * attachMarkerListeners() but without the siren "active" style state
 * machine (analysis points don't have a persistent side-panel editor).
 */
function attachAnalysisPointMarkerListeners(marker) {
    const markerElement = marker.getElement();
    if (!markerElement) {
        console.error(`Analysis point marker element not found for: ${marker.id}`);
        return;
    }

    // Left-click to select/activate the analysis point - updates this
    // marker's visual styling locally, and tells Python so it can select
    // the matching row in the Analysis Points list (one-way: Python's
    // response to that, setCurrentRow() -> currentRowChanged ->
    // _refresh_analysis_point_results(), pushes setActiveAnalysisPoint
    // back here too, but that's just a harmless redundant re-set of the
    // same id, not a loop - see app.py's _select_analysis_point_row).
    markerElement.addEventListener('click', function(e) {
        e.stopPropagation();
        e.preventDefault();
        setActiveAnalysisPoint(marker.id);
        if (pyqtBridge) {
            pyqtBridge.analysisPointActivated(marker.id);
        }
    });

    markerElement.addEventListener('contextmenu', function(e) {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        handleAnalysisPointMarkerRightClick.call(marker, e);
        return false;
    });

    // mousedown/mouseup stopPropagation() listeners removed - see the same
    // note in attachMarkerListeners above (they blocked MapLibre's own
    // drag recognition, which relies on the mousedown reaching the map).

    marker.on('dragstart', () => {
        if (pendingMoveMarker === marker) {
            pendingMoveMarker = null;
        }
        pyqtBridge.statusUpdated("Moving analysis point...");
    });
    marker.on('dragend', () => {
        const { lat: newLat, lng: newLng } = marker.getLngLat();
        marker.pointData.lat = newLat;
        marker.pointData.lng = newLng;
        marker.setDraggable(false);
        marker.getElement().style.opacity = '';
        syncAnalysisPointListWithPython();
    });
}

/**
 * Handles a right-click (contextmenu) on an existing analysis-point marker.
 */
function handleAnalysisPointMarkerRightClick(domEvent) {
    const marker = this;
    const pointId = marker.id;

    const clientX = domEvent.clientX;
    const clientY = domEvent.clientY;

    const menuItems = [
        { text: "Move Analysis Point", action: "moveAnalysisPoint" },
        { text: "Remove Analysis Point", action: "removeAnalysisPoint" },
        { text: "Analysis Point Properties", action: "editAnalysisPointProperties" }
    ];

    const { lat, lng } = marker.getLngLat();
    pyqtBridge.showContextMenu(
        JSON.stringify(menuItems),
        lat,
        lng,
        pointId,
        clientX,
        clientY
    );
}

// --- DRAG HANDLERS ---
function handleDragStart(marker) {
    // The drag actually started, so it's no longer just "pending" - stop
    // tracking it as such (dragend will turn draggable back off itself).
    if (pendingMoveMarker === marker) {
        pendingMoveMarker = null;
    }
    // Update status in the Python bar
    pyqtBridge.statusUpdated("Moving siren...");
}

function handleDragEnd(marker) {
    const { lat: newLat, lng: newLng } = marker.getLngLat();

    // 1. Update the siren data object
    marker.sirenData.lat = newLat;
    marker.sirenData.lng = newLng;

    // 2. Turn off dragging after drop and restore full opacity
    marker.setDraggable(false);
    marker.getElement().style.opacity = '';

    // 3. Notify Python of the move completion
    pyqtBridge.sirenMoveCompleted(newLat, newLng);

    // 4. Sync the new position for the editor/list on the Python side
    syncSirenListWithPython();
}

// --- PENDING MOVE MANAGEMENT ---
// "Move Siren"/"Move Analysis Point" arms a marker as draggable, but that
// shouldn't stay armed forever - if the user's next click lands somewhere
// else (the map background, or a different marker) instead of actually
// dragging it, the pending move is abandoned.

// How transparent an armed-for-"Move" marker looks, from the moment it's
// armed through the actual drag - the only visual cue that it's currently
// movable, since MapLibre's own drag cursor feedback is easy to miss.
const PENDING_MOVE_OPACITY = '0.4';

/**
 * Arms a marker as draggable and pending a move. Cancels any other
 * marker's pending move first (only one at a time).
 * @param {maplibregl.Marker} marker
 */
function beginPendingMove(marker) {
    cancelPendingMove();
    marker.setDraggable(true);
    marker.getElement().style.opacity = PENDING_MOVE_OPACITY;
    pendingMoveMarker = marker;
}

/**
 * Abandons the current pending move, if any, turning draggable back off
 * and restoring full opacity.
 */
function cancelPendingMove() {
    if (pendingMoveMarker) {
        pendingMoveMarker.setDraggable(false);
        pendingMoveMarker.getElement().style.opacity = '';
        pendingMoveMarker = null;
    }
}

/**
 * Cancels the pending move unless it's for this exact marker - used
 * wherever a click could mean either "confirming interest in the pending
 * marker" (don't cancel) or "the user's attention moved elsewhere"
 * (cancel).
 * @param {maplibregl.Marker} marker
 */
function cancelPendingMoveUnless(marker) {
    if (pendingMoveMarker && pendingMoveMarker !== marker) {
        cancelPendingMove();
    }
}

// --- ACTIVE SIREN MANAGEMENT ---
/**
 * Sets a siren as the active/selected siren and updates the Python editor.
 * @param {string} sirenId - The ID of the siren to activate
 */
function setActiveSiren(sirenId) {
    const marker = sirenMarkers.find(m => m.id === sirenId);
    if (!marker) {
        console.warn(`Marker with ID ${sirenId} not found`);
        return;
    }

    cancelPendingMoveUnless(marker);

    console.log(`Setting active siren: ${sirenId}, current position:`, marker.getLngLat());

    // Store the original position to prevent any accidental changes
    const originalLat = marker.sirenData.lat;
    const originalLng = marker.sirenData.lng;

    // Clear previous active marker styling by restyling its element in
    // place - MapLibre's Marker element is fixed at construction time
    // (unlike AdvancedMarkerElement, there's no supported way to swap it),
    // so createMarkerContent() rebuilds into the existing element instead
    // of returning a new one. No listener reattachment needed either,
    // since the element itself never changes.
    if (activeSirenId && activeSirenId !== sirenId) {
        const prevMarker = sirenMarkers.find(m => m.id === activeSirenId);
        if (prevMarker) {
            createMarkerContent(false, prevMarker.sirenData.name, prevMarker.getElement());
        }
    }

    // Set new active marker
    activeSirenId = sirenId;

    // Restyle to active pin (blue with glow) in place
    createMarkerContent(true, marker.sirenData.name, marker.getElement());

    // Ensure position hasn't changed
    const currentPos = marker.getLngLat();
    if (currentPos.lat !== originalLat || currentPos.lng !== originalLng) {
        console.warn('Position changed unexpectedly, restoring original position');
        marker.setLngLat({ lng: originalLng, lat: originalLat });
    }

    // Send the siren data to Python to update the editor
    pyqtBridge.sirenPropertiesReceived(JSON.stringify(marker.sirenData));

    console.log(`Active siren set to: ${sirenId} (${marker.sirenData.name}), position verified:`, marker.getLngLat());
}

// --- 3. CORE MAP ACTIONS (Called by handleContextMenuAction in Python) ---
/**
 * Dispatches the action requested by the Python native context menu.
 * This function is called by Python via runJavaScript.
 * @param {string} action - The action name (e.g., 'addSiren', 'removeSiren', 'moveSiren').
 * @param {number} lat - Latitude of the click event.
 * @param {number} lng - Longitude of the click event.
 * @param {string} markerId - The ID of the marker clicked, or "map" if map was clicked.
 */
function handleContextMenuAction(action, lat, lng, markerId) {
    console.log(`Handling context menu action: ${action} for marker: ${markerId}`);

    switch (action) {
        case 'addSiren':
            // Add siren triggers the dialog via Python's sirenPropertiesReceived slot
            addSiren(lat, lng);
            break;

        case 'removeSiren':
            removeSiren(markerId);
            break;

        case 'moveSiren':
            // Find the marker by ID and make it temporarily draggable
            const marker = sirenMarkers.find(m => m.id === markerId); // Changed from m.get('id')
            if (marker) {
                beginPendingMove(marker);
                pyqtBridge.statusUpdated(`Siren ${marker.sirenData.name} is now draggable. Drag and release.`);
            }
            break;

        case 'editSirenProperties':
            // This case should not be reached often if Python handles it,
            // but is a fail-safe.
            const sirenData = sirenMarkers.find(m => m.id === markerId)?.sirenData; // Changed from m.get('id')
            if (sirenData) {
                pyqtBridge.sirenPropertiesReceived(JSON.stringify(sirenData));
            }
            break;

        case 'addAnalysisPoint':
            addAnalysisPoint(lat, lng);
            break;

        case 'removeAnalysisPoint':
            removeAnalysisPoint(markerId);
            break;

        case 'moveAnalysisPoint':
            const apMarker = analysisPointMarkers.find(m => m.id === markerId);
            if (apMarker) {
                beginPendingMove(apMarker);
                pyqtBridge.statusUpdated(`Analysis point "${apMarker.pointData.name}" is now draggable. Drag and release.`);
            }
            break;

        case 'editAnalysisPointProperties':
            const pointData = analysisPointMarkers.find(m => m.id === markerId)?.pointData;
            if (pointData) {
                pyqtBridge.analysisPointPropertiesReceived(JSON.stringify(pointData));
            }
            break;

        default:
            console.warn("Unknown menu action:", action);
    }
}

// --- MARKER MANAGEMENT ---
/**
 * Creates and places a new siren marker on the map.
 * This is called when the Python context menu action 'addSiren' is selected.
 * @param {number} lat - Latitude
 * @param {number} lng - Longitude
 * @param {string} name - Optional name (for CSV import)
 * @param {number} height - Optional height in feet (for CSV import)
 * @param {string} sirenType - Optional siren type (for CSV import)
 */
function addSiren(lat, lng, name = null, height = null, sirenType = null, facingDeg = null) {
    if (!map) return;

    // 1. Create a unique ID and default data structure
    const newId = crypto.randomUUID();
    const sirenData = {
        id: newId,
        name: name || "New Siren " + (sirenMarkers.length + 1),
        lat: lat,
        lng: lng,
        height: height || 50.0,
        sirenType: sirenType || SIREN_TYPES[0],
        // Compass bearing the type's directivity 0-degree angle points to -
        // only meaningful for directional siren types (see
        // SirenDetailsEditor in app.py); null for omnidirectional ones.
        facingDeg: facingDeg
    };

    // 2. Create custom marker content
    const element = createMarkerContent(false, sirenData.name);
    element.title = String(sirenData.name); // native HTML hover tooltip, accepts numbers as siren names too

    // 3. Create the Marker - NOT draggable by default
    const newMarker = new maplibregl.Marker({
        element: element,
        anchor: 'bottom',
        draggable: false // Start as NOT draggable - only draggable when "Move Siren" is selected
    })
        .setLngLat([lng, lat])
        .addTo(map);

    // 4. Store the data and marker
    newMarker.id = newId;
    newMarker.sirenData = sirenData;

    sirenMarkers.push(newMarker);

    // 5. Attach event listeners AFTER the marker is fully created and added to array
    attachMarkerListeners(newMarker);

    console.log(`Created marker with ID: ${newId}`);

    // 6. Sync with Python
    syncSirenListWithPython();

    // 7. Set this new siren as the active siren
    setActiveSiren(newId);
}

function updateSirenProperties(jsonUpdatedData) {
    console.log(`>>> updateSirenProperties called`);
    console.log(`>>> Received type: ${typeof jsonUpdatedData}`);
    console.log(`>>> Received value: ${jsonUpdatedData}`);

    try {
        const updatedData = JSON.parse(jsonUpdatedData);
        console.log(`>>> Successfully parsed JSON`);

        const marker = sirenMarkers.find(m => m.id === updatedData.id);

        if (marker) {
            console.log(`>>> Found marker with ID: ${updatedData.id}`);

            // 1. Update the marker's internal data structure
            marker.sirenData = { ...marker.sirenData, ...updatedData };

            // 2. Rebuild the visible content in place so the name label
            // reflects the edit too - no listener reattachment needed,
            // same element (see createLabeledMarkerContent).
            const isActive = marker.id === activeSirenId;
            createMarkerContent(isActive, marker.sirenData.name, marker.getElement());
            marker.getElement().title = String(updatedData.name); // native hover tooltip

            // 3. Update marker position if lat/lng changed
            marker.setLngLat({ lng: updatedData.lng, lat: updatedData.lat });

            // 4. Re-sync the full list with Python
            syncSirenListWithPython();

            console.log(`>>> Updated marker ${updatedData.id}: position=${updatedData.lat},${updatedData.lng}`);
        } else {
            console.warn(`>>> Marker not found with ID: ${updatedData.id}`);
        }
    } catch (e) {
        console.error(`>>> JSON parse error: ${e.message}`);
        console.error(`>>> Problematic data: ${jsonUpdatedData}`);
        console.error(`>>> Stack trace:`, e.stack);
    }
}

/**
 * Removes a siren from the map.
 */
function removeSiren(sirenId) {
    const index = sirenMarkers.findIndex(m => m.id === sirenId); // Changed from m.get('id')

    if (index !== -1) {
        // 0. Don't leave a stale reference if the pending-move marker is the one being removed
        if (pendingMoveMarker === sirenMarkers[index]) {
            pendingMoveMarker = null;
        }

        // 1. Remove from map
        sirenMarkers[index].remove();

        // 2. Remove from array
        sirenMarkers.splice(index, 1);

        // 3. If this was the active siren, clear the active state
        if (activeSirenId === sirenId) {
            activeSirenId = null;
            // Optionally select another siren if any exist
            if (sirenMarkers.length > 0) {
                setActiveSiren(sirenMarkers[0].id);
            }
        }

        // 4. Notify Python
        pyqtBridge.sirenRemoved(sirenId);
        syncSirenListWithPython();
    }
}

/**
 * Clears all sirens from the map.
 */
function clearAllMarkers() {
    if (pendingMoveMarker && sirenMarkers.includes(pendingMoveMarker)) {
        pendingMoveMarker = null;
    }
    sirenMarkers.forEach(marker => marker.remove());
    sirenMarkers = [];
    activeSirenId = null; // Clear active siren
    pyqtBridge.sirenRemoved("all");
    syncSirenListWithPython();
}

/**
 * Clears all contour layers from the map.
 */
function clearContours() {
    clearCombinedModeLayers();
    if (contourLayers.length > 0) {
        contourLayers.forEach(layerInfo => {
            removeContourLevelLayer(layerInfo.sourceId, layerInfo.fillLayerId, layerInfo.lineLayerId);
        });
        contourLayers = []; // Clear the array
        console.log("All contour layers cleared.");

        // Close the control dialog since there are no contours
        if (contourControlDialog) {
            contourControlDialog.style.display = 'none';
        }
    } else {
        console.log("No contour layers to clear.");
    }
}

// --- DATA UTILITIES ---
/**
 * Gets siren data by ID.
 */
function getSirenData(sirenId) {
    const marker = sirenMarkers.find(m => m.id === sirenId); // Changed from m.get('id')
    return marker ? marker.sirenData : null;
}

/**
 * Updates a siren's position after dragging.
 */
function updateSirenPosition(sirenId, newLat, newLng) {
    const marker = sirenMarkers.find(m => m.id === sirenId); // Changed from m.get('id')
    if (marker) {
        marker.sirenData.lat = newLat;
        marker.sirenData.lng = newLng;
        // Turn draggable off after updating position from dragend
        marker.setDraggable(false);
        syncSirenListWithPython();
    }
}

/**
 * Syncs the complete siren list with Python.
 */
function syncSirenListWithPython() {
    // 1. Compile all siren data objects into a list
    const sirenDataList = sirenMarkers.map(m => m.sirenData);

    // 2. Send the full list (as JSON string) to Python for synchronization
    pyqtBridge.sirenListUpdated(JSON.stringify(sirenDataList));
}

// --- ANALYSIS POINT MARKER MANAGEMENT (mirrors siren marker management above) ---

/**
 * Creates and places a new analysis-point marker on the map. Called when
 * the "Add Analysis Point" context menu action is selected, or during CSV
 * import.
 * @param {number} lat - Latitude
 * @param {number} lng - Longitude
 * @param {string} name - Optional name (for CSV import)
 * @param {number} zAgl - Optional AGL height in meters (for CSV import), default 1.4m (~5ft)
 */
/**
 * Builds (or, given existingContainer, restyles in place) the labeled
 * pin content used for analysis point markers - shared by
 * addAnalysisPoint() and updateAnalysisPointProperties() (the latter
 * needs to rebuild it when a point is renamed). Green distinguishes
 * inactive analysis points from inactive siren markers (red); active
 * points use the same blue-with-glow "this one is selected" language as
 * active sirens, for a consistent visual vocabulary across marker types.
 * @param {boolean} isActive - Whether this marker should be styled as active
 * @param {HTMLElement} [existingContainer] - rebuild into this element instead of creating a new one
 */
function createAnalysisPointContent(name, isActive = false, existingContainer = null) {
    const pinElement = createPinElement(
        isActive ? '#4A90E2' : '#2ECC71',   // Blue when active, green when inactive
        isActive ? '#2E5C8A' : '#1E8449',   // Darker border
        isActive ? 1.3 : 1.0                // Larger when active
    );

    if (isActive) {
        pinElement.style.filter = 'drop-shadow(0 0 12px rgba(74, 144, 226, 0.8))';
    }

    pinElement.style.cursor = 'pointer';
    return createLabeledMarkerContent(pinElement, name, existingContainer);
}

/**
 * Sets an analysis point as the active/selected one, restyling it (and
 * de-styling the previously active one, if any) - mirrors setActiveSiren,
 * but without the Python editor notification, since analysis points don't
 * have a persistent side-panel editor (only the modal properties dialog,
 * opened separately - see addAnalysisPoint/handleContextMenuAction).
 * @param {string} pointId
 */
function setActiveAnalysisPoint(pointId) {
    const marker = analysisPointMarkers.find(m => m.id === pointId);
    if (!marker) {
        console.warn(`Analysis point marker with ID ${pointId} not found`);
        return;
    }

    cancelPendingMoveUnless(marker);

    if (activeAnalysisPointId && activeAnalysisPointId !== pointId) {
        const prevMarker = analysisPointMarkers.find(m => m.id === activeAnalysisPointId);
        if (prevMarker) {
            createAnalysisPointContent(prevMarker.pointData.name, false, prevMarker.getElement());
        }
    }

    activeAnalysisPointId = pointId;
    createAnalysisPointContent(marker.pointData.name, true, marker.getElement());
}

function addAnalysisPoint(lat, lng, name = null, zAgl = null) {
    if (!map) return;

    const newId = crypto.randomUUID();
    const pointData = {
        id: newId,
        name: name || "Analysis Point " + (analysisPointMarkers.length + 1),
        lat: lat,
        lng: lng,
        z_agl: (zAgl !== null && zAgl !== undefined) ? zAgl : 1.4
    };

    const element = createAnalysisPointContent(pointData.name);
    element.title = String(pointData.name); // native HTML hover tooltip

    const newMarker = new maplibregl.Marker({
        element: element,
        anchor: 'bottom',
        draggable: false
    })
        .setLngLat([lng, lat])
        .addTo(map);

    newMarker.id = newId;
    newMarker.pointData = pointData;

    analysisPointMarkers.push(newMarker);
    attachAnalysisPointMarkerListeners(newMarker);

    console.log(`Created analysis point marker with ID: ${newId}`);

    syncAnalysisPointListWithPython();

    // Set this new point as the active one (visual styling only, unlike
    // setActiveSiren - see setActiveAnalysisPoint)
    setActiveAnalysisPoint(newId);

    // Open the properties dialog immediately, same as a freshly-added siren
    // getting its properties shown - lets the user set name/height right away.
    pyqtBridge.analysisPointPropertiesReceived(JSON.stringify(pointData));
}

function updateAnalysisPointProperties(jsonUpdatedData) {
    try {
        const updatedData = JSON.parse(jsonUpdatedData);
        const marker = analysisPointMarkers.find(m => m.id === updatedData.id);

        if (marker) {
            marker.pointData = { ...marker.pointData, ...updatedData };
            // Rebuild the visible content in place so the label reflects a
            // rename too (the element's title attribute is just a hover
            // tooltip) - no listener reattachment needed, same element.
            const isActive = marker.id === activeAnalysisPointId;
            createAnalysisPointContent(marker.pointData.name, isActive, marker.getElement());
            marker.getElement().title = String(updatedData.name);
            marker.setLngLat({ lng: updatedData.lng, lat: updatedData.lat });
            syncAnalysisPointListWithPython();
        } else {
            console.warn(`Analysis point marker not found with ID: ${updatedData.id}`);
        }
    } catch (e) {
        console.error(`updateAnalysisPointProperties JSON parse error: ${e.message}`);
    }
}

/**
 * Removes an analysis point from the map.
 */
function removeAnalysisPoint(pointId) {
    const index = analysisPointMarkers.findIndex(m => m.id === pointId);
    if (index !== -1) {
        // Don't leave a stale reference if the pending-move marker is the one being removed
        if (pendingMoveMarker === analysisPointMarkers[index]) {
            pendingMoveMarker = null;
        }

        analysisPointMarkers[index].remove();
        analysisPointMarkers.splice(index, 1);

        // If this was the active analysis point, clear the active state
        // and optionally select another one if any remain (mirrors removeSiren).
        if (activeAnalysisPointId === pointId) {
            activeAnalysisPointId = null;
            if (analysisPointMarkers.length > 0) {
                setActiveAnalysisPoint(analysisPointMarkers[0].id);
            }
        }

        pyqtBridge.analysisPointRemoved(pointId);
        syncAnalysisPointListWithPython();
    }
}

/**
 * Clears all analysis points from the map.
 */
function clearAllAnalysisPoints() {
    if (pendingMoveMarker && analysisPointMarkers.includes(pendingMoveMarker)) {
        pendingMoveMarker = null;
    }
    analysisPointMarkers.forEach(marker => marker.remove());
    analysisPointMarkers = [];
    activeAnalysisPointId = null; // Clear active analysis point
    pyqtBridge.analysisPointRemoved("all");
    syncAnalysisPointListWithPython();
}

/**
 * Syncs the complete analysis point list with Python.
 */
function syncAnalysisPointListWithPython() {
    const pointDataList = analysisPointMarkers.map(m => m.pointData);
    pyqtBridge.analysisPointListUpdated(JSON.stringify(pointDataList));
}

/**
 * Handles imported analysis-point CSV data. Called by Python via
 * runJavaScript(), mirrors importSirensFromCSV().
 */
function importAnalysisPointsFromCSV(jsonPointList) {
    try {
        const pointList = JSON.parse(jsonPointList);
        const bounds = new maplibregl.LngLatBounds();

        pointList.forEach(point => {
            addAnalysisPoint(point.lat, point.lng, point.name, point.z_agl);
            bounds.extend([point.lng, point.lat]);
        });

        if (!bounds.isEmpty()) {
            map.fitBounds(bounds, { padding: 40 });
        }

        console.log(`Successfully imported and added ${pointList.length} analysis points.`);
    } catch (e) {
        console.error(`importAnalysisPointsFromCSV error: ${e.message}`);
    }
}

// --- 4. DATA VISUALIZATION (Called by Python to show results) ---

// Array of {sirenId, sirenName, level, color, sourceId, fillLayerId,
// lineLayerId, features, visible} - one entry per (siren, dB level). Each
// level is its own GeoJSON source + fill layer + line layer (a fill layer
// alone has no border, unlike Google's Data.setStyle strokeColor/Weight).
// `features` keeps the raw GeoJSON features so combined-mode rendering can
// recompute from them without querying the map/source.
let contourLayers = [];

// Synthetic layers created only for combined_max/combined_sum mode -
// {sourceId, fillLayerId, lineLayerId} - cleared whenever the display mode
// changes or contours are cleared, kept separate from contourLayers since
// they don't correspond 1:1 with a single siren.
let combinedModeLayerIds = [];

// Used only when a feature has no COLOR property (e.g. contours generated
// without level_colors, such as the FEMA-only file, if ever displayed).
const FALLBACK_CONTOUR_COLOR = '#808080';

// Default alpha for every acoustic dB-band contour (live siren contours,
// combined-mode contours, and GIS Upload/Layers contour-type layers) -
// not FEMA/EPZ/flat-GIS-layer overlays, which have their own opacities.
const DEFAULT_CONTOUR_ALPHA = 0.3;

/**
 * Adds one dB level's contour as a GeoJSON source + fill layer (the shape)
 * + line layer (the border - a plain 'fill' layer has none). Object.keys()
 * on the numeric-like level keys callers iterate over is always ascending
 * numeric order regardless of insertion order (a JS quirk), so adding
 * layers level-by-level in that order naturally stacks higher dB levels
 * on top - matching the old zIndex-by-level convention with no extra code.
 */
function addContourLevelLayer(sourceId, fillLayerId, lineLayerId, features, color) {
    map.addSource(sourceId, {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: features }
    });
    map.addLayer({
        id: fillLayerId,
        type: 'fill',
        source: sourceId,
        paint: { 'fill-color': color, 'fill-opacity': DEFAULT_CONTOUR_ALPHA }
    });
    map.addLayer({
        id: lineLayerId,
        type: 'line',
        source: sourceId,
        // Thick, mostly-solid outline - matches the flat GIS-layer look
        // (displayGISLayer's 'flat' branch) that imported contours use.
        paint: { 'line-color': color, 'line-width': 3, 'line-opacity': 0.8 }
    });
}

/** Removes one dB level's fill layer, line layer, and source (in that order - a source can't be removed while a layer still references it). */
function removeContourLevelLayer(sourceId, fillLayerId, lineLayerId) {
    if (map.getLayer(fillLayerId)) map.removeLayer(fillLayerId);
    if (map.getLayer(lineLayerId)) map.removeLayer(lineLayerId);
    if (map.getSource(sourceId)) map.removeSource(sourceId);
}

/** Removes every synthetic combined-mode layer (see combinedModeLayerIds). */
function clearCombinedModeLayers() {
    combinedModeLayerIds.forEach(ids => removeContourLevelLayer(ids.sourceId, ids.fillLayerId, ids.lineLayerId));
    combinedModeLayerIds = [];
}

/**
 * Groups a parsed GeoJSON FeatureCollection's features by their LEVEL_DB
 * property. Shared by the live displayContours() path and the persistent
 * GIS Upload layer path (displayGISLayer) so this parsing isn't duplicated.
 * Parses to Number immediately - GeoJSON properties arrive as strings, so
 * grouping/sorting on the raw string value breaks numeric ordering, and any
 * null/undefined LEVEL_DB becomes NaN which shows as "NaN dBC" downstream.
 * @param {object} geojson - Parsed GeoJSON FeatureCollection
 * @returns {Object.<string, Array>} level (as object key) -> array of features
 */
function groupContourFeaturesByLevel(geojson) {
    const featuresByLevel = {};
    (geojson.features || []).forEach(function(feature) {
        const rawLevel = feature.properties.LEVEL_DB;
        const levelNum = parseFloat(rawLevel);
        if (isNaN(levelNum)) {
            console.warn('Skipping feature with missing/non-numeric LEVEL_DB:', rawLevel);
            return;
        }
        if (!featuresByLevel[levelNum]) {
            featuresByLevel[levelNum] = [];
        }
        featuresByLevel[levelNum].push(feature);
    });
    return featuresByLevel;
}

/**
 * Enhanced displayContours function with improved rendering
 * Loads a GeoJSON string received from the Python backend and displays it as contours.
 * @param {string} geojsonString - The GeoJSON data
 * @param {string} sirenId - ID of the siren these contours belong to
 * @param {string} sirenName - Name of the siren
 */
function displayContours(geojsonString, sirenId, sirenName) {
    if (!map) {
        console.error("Map is not initialized. Cannot display contours.");
        return;
    }

    if (!mapStyleLoaded) {
        // Style not ready yet (e.g. a very fast calculation completing
        // before the MapTiler style finishes loading over the network) -
        // addSource/addLayer would throw; retry once it is.
        map.once('load', () => displayContours(geojsonString, sirenId, sirenName));
        return;
    }

    console.log(`displayContours called for siren: ${sirenName} (${sirenId})`);

    try {
        const geojson = JSON.parse(geojsonString);
        console.log(`GeoJSON parsed, features: ${geojson.features ? geojson.features.length : 'unknown'}`);

        const featuresByLevel = groupContourFeaturesByLevel(geojson);

        // Create a separate source + fill/line layer pair for EACH contour level
        Object.keys(featuresByLevel).forEach(function(level) {
            const levelNum = parseFloat(level); // key was set from a valid parseFloat above

            // Color comes from the GeoJSON itself (embedded by ContourLogic.py
            // from the level/color pairs the user chose), not recomputed here.
            const color = featuresByLevel[level][0].properties.COLOR || FALLBACK_CONTOUR_COLOR;

            const sourceId = `contour-src-${sirenId}-${level}`;
            const fillLayerId = `contour-fill-${sirenId}-${level}`;
            const lineLayerId = `contour-line-${sirenId}-${level}`;

            addContourLevelLayer(sourceId, fillLayerId, lineLayerId, featuresByLevel[level], color);

            // Store with metadata - features kept so combined-mode
            // rendering can recompute from them without querying the map.
            contourLayers.push({
                sirenId: sirenId,
                sirenName: sirenName,
                level: levelNum,
                color: color,
                sourceId: sourceId,
                fillLayerId: fillLayerId,
                lineLayerId: lineLayerId,
                features: featuresByLevel[level],
                visible: true
            });

            console.log(`Created layer for ${sirenName} at ${level} dB with color ${color}`);
        });

        console.log(`Contours loaded successfully. Total layers: ${contourLayers.length}`);

        updateContourControls();

        console.log(`Rendering complete for ${sirenName}`);

    } catch (e) {
        console.error("Error displaying GeoJSON contours:", e.message);
        console.error("Stack:", e.stack);
    }
}

/**
 * Updates the contour control dialog with current contour data
 */
function updateContourControls() {
    // Gather all unique sirens and their levels
    const sirenMap = new Map();
    
    contourLayers.forEach(function(layerInfo) {
        if (!sirenMap.has(layerInfo.sirenId)) {
            sirenMap.set(layerInfo.sirenId, {
                sirenId: layerInfo.sirenId,
                sirenName: layerInfo.sirenName,
                levels: []
            });
        }
        
        const siren = sirenMap.get(layerInfo.sirenId);
        if (!siren.levels.some(entry => entry.level === layerInfo.level)) {
            siren.levels.push({ level: layerInfo.level, color: layerInfo.color || FALLBACK_CONTOUR_COLOR });
        }
    });

    // Convert Map to Array and sort levels
    const sirenContourData = Array.from(sirenMap.values());
    sirenContourData.forEach(function(siren) {
        siren.levels.sort((a, b) => a.level - b.level); // Sort levels ascending
    });
    
    console.log('Updating contour controls with data:', sirenContourData);
    
    // Call the contour_controls.js function
    updateContourControlTree(sirenContourData);
}

// refreshMap() removed - it existed solely to fight a Google Maps
// Data-layer repaint quirk (three hand-rolled hacks: trigger 'resize',
// pan by 0 pixels, trigger 'idle') that only some code paths called,
// which is exactly why toggling a layer's visibility sometimes needed a
// mouse nudge to visually update. MapLibre's WebGL render loop repaints
// automatically on any style/data change - this whole class of bug goes
// away as a side effect of the swap.

// --- CONTOUR DISPLAY MODE MANAGEMENT ---

// Track the current display mode (individual, combined_max, combined_sum)
let contourDisplayMode = 'individual';

/**
 * Sets the contour display mode and updates the visualization
 * @param {string} mode - The display mode: 'individual', 'combined_max', or 'combined_sum'
 */
function setContourDisplayMode(mode) {
    if (!['individual', 'combined_max', 'combined_sum'].includes(mode)) {
        console.error(`Invalid contour display mode: ${mode}`);
        return;
    }
    
    console.log(`Setting contour display mode to: ${mode}`);
    contourDisplayMode = mode;
    
    // Re-render contours with the new mode
    updateContourVisualization();
}

/**
 * Updates the contour visualization based on the current display mode
 */
function updateContourVisualization() {
    if (!contourLayers || contourLayers.length === 0) {
        console.log('No contours to update');
        return;
    }

    console.log(`Updating contour visualization in ${contourDisplayMode} mode`);

    if (contourDisplayMode === 'individual') {
        // Individual mode: show all contour layers as-is
        renderIndividualContours();
    } else if (contourDisplayMode === 'combined_max') {
        // Combined Max mode: show maximum dB at each location
        renderCombinedContoursMax();
    } else if (contourDisplayMode === 'combined_sum') {
        // Combined Sum mode: show energy sum at each location
        renderCombinedContoursSum();
    }

    // Update the control dialog
    updateContourControls();
}

/**
 * Renders contours in Individual mode (default behavior)
 */
function renderIndividualContours() {
    clearCombinedModeLayers();

    // Simply show/hide all layers individually
    contourLayers.forEach(layerInfo => {
        const visibility = layerInfo.visible ? 'visible' : 'none';
        map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', visibility);
        map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', visibility);
    });

    console.log('Rendered individual contours');
}

/**
 * Renders combined contours using the maximum dB value at each location
 */
function renderCombinedContoursMax() {
    console.log('Rendering combined contours (max mode)...');

    // First, hide all individual layers and clear any previous combined-mode layers
    contourLayers.forEach(layerInfo => {
        map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', 'none');
        map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', 'none');
    });
    clearCombinedModeLayers();

    // Group features by level across all sirens - using the features kept
    // at creation time (see displayContours), no need to query the map.
    const featuresByLevel = {};

    contourLayers.forEach(layerInfo => {
        if (!layerInfo.visible) return; // Skip hidden sirens

        const level = layerInfo.level;
        if (!featuresByLevel[level]) {
            featuresByLevel[level] = [];
        }

        layerInfo.features.forEach(feature => {
            featuresByLevel[level].push({
                type: 'Feature',
                geometry: feature.geometry,
                properties: {
                    LEVEL_DB: level,
                    COLOR: layerInfo.color,
                    mode: 'combined_max'
                }
            });
        });
    });

    // Create combined layers for each level
    Object.keys(featuresByLevel).forEach(level => {
        const color = featuresByLevel[level][0].properties.COLOR || FALLBACK_CONTOUR_COLOR;

        const sourceId = `contour-combined-src-${level}`;
        const fillLayerId = `contour-combined-fill-${level}`;
        const lineLayerId = `contour-combined-line-${level}`;

        addContourLevelLayer(sourceId, fillLayerId, lineLayerId, featuresByLevel[level], color);
        combinedModeLayerIds.push({ sourceId, fillLayerId, lineLayerId });

        console.log(`Created combined layer for ${level} dB (${featuresByLevel[level].length} features)`);
    });

    console.log('Combined contours (max) rendering complete');
}

/**
 * Renders combined contours using energy sum (logarithmic addition of dB)
 * Note: This is a simplified version that combines at the feature level -
 * it just re-shows the individual layers unchanged (same limitation as
 * before this port; true energy addition would require grid-based
 * computation in Python, which is out of scope here).
 */
function renderCombinedContoursSum() {
    console.log('Rendering combined contours (sum mode)...');

    clearCombinedModeLayers();

    // Group by siren to show combined effect
    const visibleSirens = new Set();
    contourLayers.forEach(layerInfo => {
        if (layerInfo.visible) {
            visibleSirens.add(layerInfo.sirenId);
        }
    });

    console.log(`Combining contours from ${visibleSirens.size} sirens`);

    // Show/hide all layers - styling is already correct from creation time
    contourLayers.forEach(layerInfo => {
        const visibility = layerInfo.visible ? 'visible' : 'none';
        map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', visibility);
        map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', visibility);
    });

    console.log('Combined contours (sum) rendering complete');
    console.log('Note: True energy addition requires grid-based computation');
}


// --- CSV IMPORT UTILITIES (Called by Python after file read) ---

/**
 * Handles the imported siren data and adds markers to the map.
 * Called by Python via runJavaScript().
 */
function importSirensFromCSV(jsonSirenList) {
    try {
        const sirenList = JSON.parse(jsonSirenList);

        const bounds = new maplibregl.LngLatBounds();

        // Clear map if starting over (Python handles the clearAllMarkers command explicitly)
        // Here we just add the new sirens

        sirenList.forEach(siren => {
            // Note: The CSV headers are mapped to the sirenData properties in Python
            addSiren(siren.lat, siren.lng, siren.name, siren.height, siren.sirenType, siren.facingDeg);
            console.log('trying to add a siren')
            // Extend the bounds to include this new siren's location
            bounds.extend([siren.lng, siren.lat]);
        });

        // Fit the map view to the bounds of the imported sirens, capped at
        // zoom 12 - MapLibre's fitBounds takes maxZoom directly, no
        // separate one-shot 'idle' listener needed the way Google did.
        if (!bounds.isEmpty()) {
            map.fitBounds(bounds, { padding: 40, maxZoom: 12 });
        }

        console.log(`Successfully imported and added ${sirenList.length} sirens.`);

    } catch (e) {
        console.error("Error importing siren data from CSV JSON:", e.message);
    }
}

// ========================================
// ADDITIONS FOR map_logic.js
// Add these functions to handle combined contour FEMA overlays
// ========================================

/**
 * Removes every FEMA compliance overlay layer/source currently on the map
 * (both the compliant/green and non-compliant/gray layers) and resets the
 * tracking array. Called before a fresh analysis is displayed - without
 * this, a second FEMA run hit map.addSource() on IDs that still existed
 * from the first run, threw inside displayFEMACompliant's try/catch, and
 * silently left the stale first-run layers on the map forever - and
 * nothing cleared them on "New Case"/"Open Case" either, which is exactly
 * how green areas were surviving a scenario reset (Bruce, 2026-11-11).
 */
function clearFEMAOverlay() {
    (window.femaOverlayLayers || []).forEach(layerInfo => {
        removeContourLevelLayer(layerInfo.sourceId, layerInfo.fillLayerId, layerInfo.lineLayerId);
    });
    window.femaOverlayLayers = [];
}

/**
 * Shows or hides the FEMA compliance overlay. sirenId selects which
 * tracked layer(s) to affect - 'combined_compliant'/'combined_noncompliant'
 * for just one, or 'all' (or omitted) for every tracked FEMA layer. The
 * "Show FEMA Compliance Overlay" checkbox toggles 'all', since it's meant
 * to control the compliant and non-compliant layers together as one unit.
 */
function toggleFEMAOverlay(sirenId, isVisible) {
    if (!map) return;
    const visibility = isVisible ? 'visible' : 'none';
    const layers = window.femaOverlayLayers || [];
    const targets = (!sirenId || sirenId === 'all')
        ? layers
        : layers.filter(layerInfo => layerInfo.sirenId === sirenId);

    targets.forEach(layerInfo => {
        map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', visibility);
        map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', visibility);
        layerInfo.visible = isVisible;
    });
}

/**
 * Display FEMA compliant areas (for combined contours)
 * Called from Python after FEMA compliance analysis
 */
function displayFEMACompliant(geojsonString) {
    if (!map) {
        console.error("Map is not initialized. Cannot display FEMA compliant areas.");
        return;
    }

    if (!mapStyleLoaded) {
        map.once('load', () => displayFEMACompliant(geojsonString));
        return;
    }

    console.log("Loading FEMA compliant areas for combined contour");
    clearFEMAOverlay();
    try {
        const geojsonData = JSON.parse(geojsonString);

        if (!geojsonData.features || geojsonData.features.length === 0) {
            console.log("No FEMA compliant areas found");
            return;
        }

        console.log(`FEMA compliant overlay has ${geojsonData.features.length} feature(s)`);

        const sourceId = 'fema-src-combined_compliant';
        const fillLayerId = 'fema-fill-combined_compliant';
        const lineLayerId = 'fema-line-combined_compliant';

        // Subtle green overlay - added before the non-compliant layer so
        // it renders underneath (MapLibre stacks layers in add order).
        map.addSource(sourceId, { type: 'geojson', data: geojsonData });
        map.addLayer({
            id: fillLayerId,
            type: 'fill',
            source: sourceId,
            paint: { 'fill-color': '#00FF00', 'fill-opacity': 0.1 }
        });
        map.addLayer({
            id: lineLayerId,
            type: 'line',
            source: sourceId,
            paint: { 'line-color': '#00AA00', 'line-width': 1, 'line-opacity': 0.3 }
        });

        // Click handler - e.features[0].properties is already a plain
        // object (MapLibre parses GeoJSON properties directly), unlike
        // Google's Data API forEachProperty() iteration.
        map.on('click', fillLayerId, function(e) {
            const properties = e.features[0].properties;

            const area_m2 = properties.AREA_M2 || 0;
            const area_km2 = (area_m2 / 1e6).toFixed(2);
            const population = properties.POPULATION || 0;

            const infoContent = `
                <div style="font-family: Arial, sans-serif;">
                    <h3 style="margin: 0 0 10px 0; color: #00AA00;">✅ FEMA Compliant Area</h3>
                    <p style="margin: 5px 0;"><strong>Area:</strong> ${area_m2.toLocaleString()} m² (${area_km2} km²)</p>
                    <p style="margin: 5px 0;"><strong>Population:</strong> ${population.toLocaleString()}</p>
                    <p style="margin: 5px 0; font-size: 12px; color: #666;">
                        ${properties.DESCRIPTION || 'Area meeting FEMA siren coverage requirements'}
                    </p>
                </div>
            `;

            new maplibregl.Popup({ closeButton: true, closeOnClick: true })
                .setLngLat(e.lngLat)
                .setHTML(infoContent)
                .addTo(map);
        });

        // Store layer info for combined contour
        window.femaOverlayLayers.push({
            sirenId: 'combined_compliant',
            sirenName: 'Combined (Compliant)',
            sourceId: sourceId,
            fillLayerId: fillLayerId,
            lineLayerId: lineLayerId,
            visible: true,
            type: 'compliant'
        });

        console.log("FEMA compliant areas loaded successfully");

    } catch (e) {
        console.error("Error displaying FEMA compliant areas:", e.message);
    }
}

/**
 * Display FEMA non-compliant areas (for combined contours)
 * Called from Python after FEMA compliance analysis
 */
function displayFEMANonCompliant(geojsonString) {
    if (!map) {
        console.error("Map is not initialized. Cannot display FEMA non-compliant areas.");
        return;
    }

    if (!mapStyleLoaded) {
        map.once('load', () => displayFEMANonCompliant(geojsonString));
        return;
    }

    console.log("Loading FEMA non-compliant areas for combined contour");

    try {
        const geojsonData = JSON.parse(geojsonString);

        if (!geojsonData.features || geojsonData.features.length === 0) {
            console.log("No FEMA non-compliant areas found");
            return;
        }

        console.log(`FEMA non-compliant overlay has ${geojsonData.features.length} feature(s)`);

        const sourceId = 'fema-src-combined_noncompliant';
        const fillLayerId = 'fema-fill-combined_noncompliant';
        const lineLayerId = 'fema-line-combined_noncompliant';

        // Transparent white fill, solid white border - not clickable (the
        // old version attached a click handler but also set
        // clickable: false, which made it permanently unreachable; no
        // click handler is attached here either, matching actual behavior).
        map.addSource(sourceId, { type: 'geojson', data: geojsonData });
        map.addLayer({
            id: fillLayerId,
            type: 'fill',
            source: sourceId,
            paint: { 'fill-color': '#545353', 'fill-opacity': 0.4 }
        });
        map.addLayer({
            id: lineLayerId,
            type: 'line',
            source: sourceId,
            paint: { 'line-color': '#FFFFFF', 'line-width': 1, 'line-opacity': 1.0 }
        });

        // Store layer info for combined contour
        if (!window.femaOverlayLayers) {
            window.femaOverlayLayers = [];
        }

        window.femaOverlayLayers.push({
            sirenId: 'combined_noncompliant',
            sirenName: 'Combined (Non-Compliant)',
            sourceId: sourceId,
            fillLayerId: fillLayerId,
            lineLayerId: lineLayerId,
            visible: true,
            type: 'noncompliant'
        });

        console.log("FEMA non-compliant areas loaded successfully");

        // Update the checkbox in the UI if it exists
        const femaCheckbox = document.getElementById('fema-combined_noncompliant');
        if (femaCheckbox) {
            femaCheckbox.checked = true;
        }

    } catch (e) {
        console.error("Error displaying FEMA non-compliant areas:", e.message);
    }
}

/**
 * Helper function to create a stippled polygon
 * @param {Array} paths - Array of {lat, lng} coordinates
 * @param {Object} properties - Feature properties from GeoJSON
 * @param {string} type - 'compliant' or 'noncompliant'
 */
/**
 * Toggle EPZ boundary visibility
 * Called from Python when EPZ checkbox is toggled
 */
function toggleEPZBoundary(isVisible) {
    if (!map) {
        console.error("Map not initialized");
        return;
    }

    if (!window.epzBoundaryLayerIds) {
        console.warn("No EPZ boundary loaded to toggle");
        return;
    }

    const visibility = isVisible ? 'visible' : 'none';
    map.setLayoutProperty(window.epzBoundaryLayerIds.fillLayerId, 'visibility', visibility);
    map.setLayoutProperty(window.epzBoundaryLayerIds.lineLayerId, 'visibility', visibility);

    console.log("EPZ boundary visibility set to:", isVisible);
}

/**
 * Displays an EPZ (Emergency Planning Zone) boundary on the map.
 * @param {string} geojsonStr - GeoJSON string containing the boundary geometry
 */
function displayEPZBoundary(geojsonStr) {
    if (!map) {
        console.error("Map not initialized");
        return;
    }

    if (!mapStyleLoaded) {
        map.once('load', () => displayEPZBoundary(geojsonStr));
        return;
    }

    try {
        // Remove existing EPZ boundary if present
        if (window.epzBoundaryLayerIds) {
            removeContourLevelLayer(
                window.epzBoundaryLayerIds.sourceId,
                window.epzBoundaryLayerIds.fillLayerId,
                window.epzBoundaryLayerIds.lineLayerId
            );
            window.epzBoundaryLayerIds = null;
        }

        // Parse the GeoJSON
        const geojsonData = JSON.parse(geojsonStr);

        if (!geojsonData.features || geojsonData.features.length === 0) {
            console.error("No features in EPZ GeoJSON");
            return;
        }

        const sourceId = 'epz-src-boundary';
        const fillLayerId = 'epz-fill-boundary';
        const lineLayerId = 'epz-line-boundary';

        map.addSource(sourceId, { type: 'geojson', data: geojsonData });
        map.addLayer({
            id: fillLayerId,
            type: 'fill',
            source: sourceId,
            paint: { 'fill-color': '#FFA500', 'fill-opacity': 0.15 }
        });
        map.addLayer({
            id: lineLayerId,
            type: 'line',
            source: sourceId,
            paint: { 'line-color': '#FF6600', 'line-width': 3, 'line-opacity': 0.8 }
        });

        window.epzBoundaryLayerIds = { sourceId, fillLayerId, lineLayerId };

        // Fit map to show every ring of every feature, not just the first
        const bounds = new maplibregl.LngLatBounds();
        let hasCoords = false;
        geojsonData.features.forEach(feature => {
            const geometry = feature.geometry;
            if (!geometry) return;
            const polygons = geometry.type === 'MultiPolygon' ? geometry.coordinates : [geometry.coordinates];
            polygons.forEach(rings => {
                rings.forEach(ring => {
                    ring.forEach(coord => {
                        bounds.extend(coord);
                        hasCoords = true;
                    });
                });
            });
        });

        if (hasCoords) {
            map.fitBounds(bounds, { padding: 40 });
        }

        console.log("EPZ boundary displayed successfully");

    } catch (e) {
        console.error("Error displaying EPZ boundary:", e);
    }
}

/**
 * Displays a persistent GIS Upload layer on the map - either a multi-level
 * contour (styleInfo.type === 'contour', LEVEL_DB/COLOR feature properties,
 * same rendering as the live displayContours()) or a single flat-styled
 * polygon (styleInfo.type === 'flat', e.g. an imported ambient noise
 * region). Stored independently in window.gisLayers - never touched by
 * clearContours() or the live contour display-mode logic.
 * @param {string} id - Unique layer id
 * @param {string} geojsonStr - GeoJSON string for this layer
 * @param {string} name - Layer name (shown in the flat-type info window)
 * @param {string} styleInfoStr - JSON string: {type:'contour'} or {type:'flat', color, value}
 */
function displayGISLayer(id, geojsonStr, name, styleInfoStr) {
    if (!map) {
        console.error("Map not initialized");
        return;
    }

    if (!mapStyleLoaded) {
        map.once('load', () => displayGISLayer(id, geojsonStr, name, styleInfoStr));
        return;
    }

    try {
        const geojson = JSON.parse(geojsonStr);
        const styleInfo = JSON.parse(styleInfoStr);

        if (styleInfo.type === 'contour') {
            // Same per-level source+fill+line approach as the live
            // contours (displayContours) - just namespaced under this
            // layer's own id and tracked in window.gisLayers instead of
            // the contourLayers array.
            const featuresByLevel = groupContourFeaturesByLevel(geojson);
            const layerIds = [];

            Object.keys(featuresByLevel).forEach(function(level) {
                const color = featuresByLevel[level][0].properties.COLOR || FALLBACK_CONTOUR_COLOR;
                const sourceId = `gis-src-${id}-${level}`;
                const fillLayerId = `gis-fill-${id}-${level}`;
                const lineLayerId = `gis-line-${id}-${level}`;

                addContourLevelLayer(sourceId, fillLayerId, lineLayerId, featuresByLevel[level], color);
                layerIds.push({ sourceId, fillLayerId, lineLayerId, level: Number(level) });
            });

            window.gisLayers[id] = { type: 'contour', layerIds: layerIds };
            console.log(`GIS contour layer "${name}" displayed (${layerIds.length} level(s))`);

        } else {
            // Flat type: single color, one source covering every feature -
            // MapLibre consumes the GeoJSON directly (handles Polygon AND
            // MultiPolygon, and multiple features, correctly - unlike the
            // old manual coordinate extraction, which only ever read the
            // first ring of the first feature's first polygon).
            if (!geojson.features || geojson.features.length === 0) {
                console.error("No features in GIS layer GeoJSON");
                return;
            }

            const color = styleInfo.color || '#3388ff';
            const sourceId = `gis-src-${id}`;
            const fillLayerId = `gis-fill-${id}`;
            const lineLayerId = `gis-line-${id}`;

            map.addSource(sourceId, { type: 'geojson', data: geojson });
            map.addLayer({
                id: fillLayerId,
                type: 'fill',
                source: sourceId,
                paint: { 'fill-color': color, 'fill-opacity': 0.2 }
            });
            map.addLayer({
                id: lineLayerId,
                type: 'line',
                source: sourceId,
                paint: { 'line-color': color, 'line-width': 3, 'line-opacity': 0.8 }
            });

            const infoText = (styleInfo.value !== undefined && styleInfo.value !== null)
                ? `<strong>${name}</strong><br>Value: ${styleInfo.value}`
                : `<strong>${name}</strong>`;

            // A Popup replaces Google's InfoWindow; map.on('click', layerId, ...)
            // only fires for clicks that actually hit this layer's rendered features.
            const popup = new maplibregl.Popup({ closeButton: true, closeOnClick: true });
            const clickHandler = (e) => {
                popup.setLngLat(e.lngLat).setHTML(infoText).addTo(map);
            };
            map.on('click', fillLayerId, clickHandler);

            window.gisLayers[id] = {
                type: 'flat',
                sourceId: sourceId,
                fillLayerId: fillLayerId,
                lineLayerId: lineLayerId,
                popup: popup,
                clickHandler: clickHandler
            };
            console.log(`GIS flat layer "${name}" displayed successfully`);
        }
    } catch (e) {
        console.error("Error displaying GIS layer:", e);
    }
}

/**
 * Removes a GIS Upload layer from the map permanently.
 * @param {string} id - Layer id to remove
 */
function removeGISLayer(id) {
    const entry = window.gisLayers[id];
    if (!entry) {
        console.warn("No GIS layer found with id:", id);
        return;
    }

    if (entry.type === 'contour') {
        entry.layerIds.forEach(ids => removeContourLevelLayer(ids.sourceId, ids.fillLayerId, ids.lineLayerId));
    } else {
        map.off('click', entry.fillLayerId, entry.clickHandler);
        entry.popup.remove();
        removeContourLevelLayer(entry.sourceId, entry.fillLayerId, entry.lineLayerId);
    }
    delete window.gisLayers[id];

    console.log("GIS layer removed:", id);
}

/**
 * Shows or hides one GIS Upload layer, independent of every other layer -
 * called from Python when that layer's row checkbox is toggled.
 * @param {string} id - Layer id
 * @param {boolean} isVisible
 */
function setGISLayerVisible(id, isVisible) {
    const entry = window.gisLayers[id];
    if (!entry) {
        console.warn("No GIS layer found with id:", id);
        return;
    }

    const visibility = isVisible ? 'visible' : 'none';

    if (entry.type === 'contour') {
        entry.layerIds.forEach(ids => {
            map.setLayoutProperty(ids.fillLayerId, 'visibility', visibility);
            map.setLayoutProperty(ids.lineLayerId, 'visibility', visibility);
        });
    } else {
        map.setLayoutProperty(entry.fillLayerId, 'visibility', visibility);
        map.setLayoutProperty(entry.lineLayerId, 'visibility', visibility);
    }

    console.log(`GIS layer ${id} visibility set to:`, isVisible);
}

/**
 * Shows or hides a single dB level within one GIS Upload contour layer,
 * independent of its other levels - called from Python when a level's own
 * checkbox (under a contour-type layer row) is toggled. No-op for a
 * 'flat' layer, which has no levels.
 * @param {string} id - Layer id
 * @param {number} level - LEVEL_DB value to toggle
 * @param {boolean} isVisible
 */
function setGISLayerLevelVisible(id, level, isVisible) {
    const entry = window.gisLayers[id];
    if (!entry || entry.type !== 'contour') {
        console.warn("No GIS contour layer found with id:", id);
        return;
    }

    const visibility = isVisible ? 'visible' : 'none';
    const match = entry.layerIds.find(ids => ids.level === Number(level));
    if (!match) {
        console.warn(`No level ${level} found on GIS layer:`, id);
        return;
    }

    map.setLayoutProperty(match.fillLayerId, 'visibility', visibility);
    map.setLayoutProperty(match.lineLayerId, 'visibility', visibility);

    console.log(`GIS layer ${id} level ${level} visibility set to:`, isVisible);
}

// MapLibre has no built-in "script loaded, now call my init function"
// callback the way the old Google Maps script tag's callback=initMap query
// param provided - this script is injected inline in the HTML body (after
// the #map div and the MapLibre library's own <script> tag in <head>), so
// everything initMap() needs already exists by the time this line runs.
initMap();