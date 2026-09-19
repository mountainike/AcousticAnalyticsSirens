/**
 * Wraps a PinElement with a persistent text label above it, for use as an
 * AdvancedMarkerElement's `content`. The label goes ABOVE the pin (not
 * below) deliberately: AdvancedMarkerElement anchors content at the bottom
 * of whatever element it's given, and the pin's own bottom tip needs to
 * stay at that anchor point so the marker still points at the true
 * coordinate - putting the label below would shift the anchor down to the
 * label instead.
 * @param {HTMLElement} pinContentElement - a PinElement's .element (or any content)
 * @param {string} labelText
 * @returns {HTMLElement} A container combining the label and pin content
 */
function createLabeledMarkerContent(pinContentElement, labelText) {
    const container = document.createElement('div');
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

    container.appendChild(label);            // label on top
    container.appendChild(pinContentElement); // pin below - its tip stays the anchor point

    return container;
}

/**
 * Creates a custom marker element with proper styling for active/inactive
 * states, labeled with the siren's name above the pin.
 * @param {boolean} isActive - Whether this marker should be styled as active
 * @param {string} name - Siren name to show as a label above the pin
 * @returns {HTMLElement} The marker content element
 */
function createMarkerContent(isActive = false, name = '') {
    // Create a PinElement with styling based on active state
    const pinElement = new google.maps.marker.PinElement({
        background: isActive ? '#4A90E2' : '#FF0000',      // Blue when active, red when inactive
        borderColor: isActive ? '#2E5C8A' : '#CC0000',     // Darker border
        glyphColor: '#FFFFFF',                              // White icon inside
        scale: isActive ? 1.3 : 1.0                       // Larger when active
    });

    // Add glow effect for active markers
    if (isActive) {
        pinElement.element.style.filter = 'drop-shadow(0 0 12px rgba(74, 144, 226, 0.8))';
    }

    // Add pointer cursor on hover
    pinElement.element.style.cursor = 'pointer';

    return createLabeledMarkerContent(pinElement.element, name);
}// Note: API_KEY is now extracted from the Python backend for security and injected into the HTML.
// The constant definition below is for reference in the JS code only.

let map;
let sirenMarkers = []; // Stores Google Maps marker objects
let analysisPointMarkers = []; // Stores Google Maps marker objects for user analysis points
let pyqtBridge = null; // Python communication bridge object (QWebChannel)
let activeMarkerId = null; // ID of the marker currently being moved or edited
let activeSirenId = null; // ID of the currently selected/active siren
let epzBoundaryLayer = null; // Stores the EPZ boundary data layer
window.gisLayers = {}; // GIS Upload tab's persistent layers: id -> {type:'flat', polygon, infoWindow} or {type:'contour', dataLayers}. Independent of contourLayers/clearContours() below.

// Constants used for siren categorization in the properties dialog
let SIREN_TYPES = ['Type A', 'Type B', 'Type C', 'Type D']; // Default fallback
const API_KEY = 'AIzaSyB-Op9mKMqUWwcYrPDNWXkSAB0sBFi94FI';

// --- 1. INITIALIZATION & COMMUNICATION SETUP ---

/**
 * The primary function called by the Google Maps API script after it loads.
 */
function initMap() {
    console.log("Map initialization started.");

    // Asheville, NC coordinates (the default center)
    const center = { lat: 35.595, lng: -82.551 };

    // The map object is created with mapId required for AdvancedMarkerElement
    map = new google.maps.Map(document.getElementById("map"), {
        zoom: 12,
        center: center,
        gestureHandling: "greedy",
        disableDefaultUI: true,
        mapId: "SIREN_ANALYSIS_MAP" // Required for AdvancedMarkerElement
    });

    // Add mousemove listener to update coordinates display
    map.addListener('mousemove', (event) => {
        const lat = event.latLng.lat().toFixed(6);
        const lng = event.latLng.lng().toFixed(6);
        document.getElementById('coordinates-display').textContent = `Lat: ${lat}, Lng: ${lng}`;
    });
    
    // Setup communication channel after map is initialized
    setupWebChannel();

    // Setup initial event listener for placing a new siren
    map.addListener('rightclick', handleMapRightClick);

    setupLocationSearch();
}

/**
 * Switches the map's base layer.
 * @param {string} typeId - One of 'roadmap', 'satellite', or 'terrain'
 */
function setBaseMapType(typeId) {
    if (!map) {
        console.error("Map not initialized");
        return;
    }
    map.setMapTypeId(typeId);
    console.log("Base map switched to:", typeId);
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
 * (e.g. "35.595, -82.551"), then falls back to a Places (New) text search
 * for addresses, place names, and regions (e.g. "Puerto Rico").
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

    // Fall back to Places API (New) text search for addresses/place names/regions
    try {
        const { Place } = google.maps.places;
        const request = {
            textQuery: query,
            fields: ['location', 'viewport', 'displayName']
        };
        const { places } = await Place.searchByText(request);

        if (!places || places.length === 0) {
            console.warn('Search: no results found for', query);
            input.classList.add('search-error');
            return;
        }

        const place = places[0];
        if (place.viewport) {
            map.fitBounds(place.viewport);
        } else if (place.location) {
            map.setCenter(place.location);
            map.setZoom(14);
        }
        console.log(`Search: moved to "${place.displayName}" for query "${query}"`);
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
function handleMapRightClick(event, markerId = null) {
    if (!pyqtBridge) {
        console.error("Communication bridge not ready.");
        return;
    }
    console.log("DEBUG JS: Map Right Click. Generating Menu.");

    const lat = event.latLng.lat();
    const lng = event.latLng.lng();
    
    // --- NEW: Capture viewport coordinates ---
    const clientX = event.domEvent.clientX;
    const clientY = event.domEvent.clientY;
    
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
 * For AdvancedMarkerElement, we need to attach to the content element.
 */
function attachMarkerListeners(marker) {
    // Get the marker's DOM element (the custom content we created)
    const markerElement = marker.content;
    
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
        
        // Prevent all mouse events from affecting the map
        markerElement.addEventListener('mousedown', function(e) {
            console.log(`>>> MOUSEDOWN on marker ${marker.id}, button: ${e.button}`);
            e.stopPropagation();
        });
        
        markerElement.addEventListener('mouseup', function(e) {
            console.log(`>>> MOUSEUP on marker ${marker.id}, button: ${e.button}`);
            e.stopPropagation();
        });
        
        console.log(`Attached listeners to marker: ${marker.id}`);
    } else {
        console.error(`Marker element not found for marker: ${marker.id}`);
    }
    
    // Listener for drag start/end events
    marker.addListener('dragstart', handleDragStart);
    marker.addListener('dragend', handleDragEnd);
}

/**
 * Handles a right-click (contextmenu) on an existing marker to show the context menu.
 */
function handleMarkerRightClick(domEvent) {
    // 'this' refers to the marker
    const marker = this;
    const sirenId = marker.id; // Changed from marker.get('id')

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
    
    // Send the coordinates to Python
    pyqtBridge.showContextMenu(
        JSON.stringify(menuItems),
        marker.position.lat,
        marker.position.lng,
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
    const markerElement = marker.content;
    if (!markerElement) {
        console.error(`Analysis point marker element not found for: ${marker.id}`);
        return;
    }

    markerElement.addEventListener('contextmenu', function(e) {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        handleAnalysisPointMarkerRightClick.call(marker, e);
        return false;
    });

    markerElement.addEventListener('mousedown', function(e) { e.stopPropagation(); });
    markerElement.addEventListener('mouseup', function(e) { e.stopPropagation(); });

    marker.addListener('dragstart', () => pyqtBridge.statusUpdated("Moving analysis point..."));
    marker.addListener('dragend', function(event) {
        const newLat = event.latLng.lat();
        const newLng = event.latLng.lng();
        marker.pointData.lat = newLat;
        marker.pointData.lng = newLng;
        marker.gmpDraggable = false;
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

    pyqtBridge.showContextMenu(
        JSON.stringify(menuItems),
        marker.position.lat,
        marker.position.lng,
        pointId,
        clientX,
        clientY
    );
}

// --- DRAG HANDLERS ---
function handleDragStart() {
    // Update status in the Python bar
    pyqtBridge.statusUpdated("Moving siren...");
}

function handleDragEnd(event) {
    const marker = this;
    const newLat = event.latLng.lat();
    const newLng = event.latLng.lng();
    
    // 1. Update the siren data object
    marker.sirenData.lat = newLat;
    marker.sirenData.lng = newLng;
    
    // 2. Turn off dragging after drop
    marker.gmpDraggable = false;
    
    // 3. Notify Python of the move completion
    pyqtBridge.sirenMoveCompleted(newLat, newLng);

    // 4. Sync the new position for the editor/list on the Python side
    syncSirenListWithPython(); 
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
    
    console.log(`Setting active siren: ${sirenId}, current position:`, marker.position);
    
    // Store the original position to prevent any accidental changes
    const originalLat = marker.sirenData.lat;
    const originalLng = marker.sirenData.lng;
    
    // Clear previous active marker styling by replacing its content
    if (activeSirenId && activeSirenId !== sirenId) {
        const prevMarker = sirenMarkers.find(m => m.id === activeSirenId);
        if (prevMarker) {
            // Replace with inactive pin (red, no glow)
            prevMarker.content = createMarkerContent(false, prevMarker.sirenData.name);
            // Reattach listeners to the new content
            attachMarkerListeners(prevMarker);
        }
    }

    // Set new active marker
    activeSirenId = sirenId;

    // Replace with active pin (blue with glow)
    marker.content = createMarkerContent(true, marker.sirenData.name);
    // Reattach listeners to the new content
    attachMarkerListeners(marker);
    
    // Ensure position hasn't changed
    if (marker.position.lat !== originalLat || marker.position.lng !== originalLng) {
        console.warn('Position changed unexpectedly, restoring original position');
        marker.position = { lat: originalLat, lng: originalLng };
    }
    
    // Send the siren data to Python to update the editor
    pyqtBridge.sirenPropertiesReceived(JSON.stringify(marker.sirenData));
    
    console.log(`Active siren set to: ${sirenId} (${marker.sirenData.name}), position verified:`, marker.position);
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
                marker.gmpDraggable = true;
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
                apMarker.gmpDraggable = true;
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
 * Creates and places a new siren marker on the map using AdvancedMarkerElement.
 * This is called when the Python context menu action 'addSiren' is selected.
 * @param {number} lat - Latitude
 * @param {number} lng - Longitude
 * @param {string} name - Optional name (for CSV import)
 * @param {number} height - Optional height in feet (for CSV import)
 * @param {string} sirenType - Optional siren type (for CSV import)
 */
function addSiren(lat, lng, name = null, height = null, sirenType = null) {
    if (!map) return;

    // 1. Create a unique ID and default data structure
    const newId = crypto.randomUUID();
    const sirenData = {
        id: newId,
        name: name || "New Siren " + (sirenMarkers.length + 1),
        lat: lat,
        lng: lng,
        height: height || 50.0,
        sirenType: sirenType || SIREN_TYPES[0]
    };

    // 2. Create custom marker content
    const markerContent = createMarkerContent(false, sirenData.name);

    // 3. Create the AdvancedMarkerElement - NOT draggable by default
    const newMarker = new google.maps.marker.AdvancedMarkerElement({
        position: { lat: lat, lng: lng },
        map: map,
        title: String(sirenData.name), // This allows us to accept numbers as siren names
        content: markerContent,
        gmpDraggable: false // Start as NOT draggable - only draggable when "Move Siren" is selected
    });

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

            // 2. Update the visual title (hover tooltip) on the map
            marker.title = String(updatedData.name);

            // 2b. Rebuild the visible content so the name label reflects
            // the edit too (marker.title alone is just a hover tooltip,
            // not the persistent on-map label).
            const isActive = marker.id === activeSirenId;
            marker.content = createMarkerContent(isActive, marker.sirenData.name);
            attachMarkerListeners(marker);

            // 3. Update marker position if lat/lng changed
            const newPosition = { lat: updatedData.lat, lng: updatedData.lng };
            marker.position = newPosition;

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
        // 1. Remove from map
        sirenMarkers[index].map = null;
        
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
    sirenMarkers.forEach(marker => marker.map = null);
    sirenMarkers = [];
    activeSirenId = null; // Clear active siren
    pyqtBridge.sirenRemoved("all");
    syncSirenListWithPython();
}

/**
 * Clears all contour layers from the map.
 */
function clearContours() {
    if (contourLayers.length > 0) {
        contourLayers.forEach(layer => {
            layer.layer.setMap(null); // Remove from map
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
        marker.gmpDraggable = false;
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
 * Builds the labeled green-pin content used for analysis point markers -
 * shared by addAnalysisPoint() and updateAnalysisPointProperties() (the
 * latter needs to rebuild it when a point is renamed).
 */
function createAnalysisPointContent(name) {
    // Green pin distinguishes analysis points from siren markers (red/blue).
    const pinElement = new google.maps.marker.PinElement({
        background: '#2ECC71',
        borderColor: '#1E8449',
        glyphColor: '#FFFFFF',
        scale: 1.0
    });
    pinElement.element.style.cursor = 'pointer';
    return createLabeledMarkerContent(pinElement.element, name);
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

    const newMarker = new google.maps.marker.AdvancedMarkerElement({
        position: { lat: lat, lng: lng },
        map: map,
        title: String(pointData.name),
        content: createAnalysisPointContent(pointData.name),
        gmpDraggable: false
    });

    newMarker.id = newId;
    newMarker.pointData = pointData;

    analysisPointMarkers.push(newMarker);
    attachAnalysisPointMarkerListeners(newMarker);

    console.log(`Created analysis point marker with ID: ${newId}`);

    syncAnalysisPointListWithPython();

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
            marker.title = String(updatedData.name);
            // Rebuild the visible content so the label reflects a rename
            // too (marker.title alone is just a hover tooltip).
            marker.content = createAnalysisPointContent(marker.pointData.name);
            attachAnalysisPointMarkerListeners(marker);
            marker.position = { lat: updatedData.lat, lng: updatedData.lng };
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
        analysisPointMarkers[index].map = null;
        analysisPointMarkers.splice(index, 1);
        pyqtBridge.analysisPointRemoved(pointId);
        syncAnalysisPointListWithPython();
    }
}

/**
 * Clears all analysis points from the map.
 */
function clearAllAnalysisPoints() {
    analysisPointMarkers.forEach(marker => marker.map = null);
    analysisPointMarkers = [];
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
        const bounds = new google.maps.LatLngBounds();

        pointList.forEach(point => {
            addAnalysisPoint(point.lat, point.lng, point.name, point.z_agl);
            bounds.extend({ lat: point.lat, lng: point.lng });
        });

        if (!bounds.isEmpty()) {
            map.fitBounds(bounds);
        }

        console.log(`Successfully imported and added ${pointList.length} analysis points.`);
    } catch (e) {
        console.error(`importAnalysisPointsFromCSV error: ${e.message}`);
    }
}

// --- 4. DATA VISUALIZATION (Called by Python to show results) ---

let contourLayers = [];  // Array of {sirenId, level, color, layer}

// Used only when a feature has no COLOR property (e.g. contours generated
// without level_colors, such as the FEMA-only file, if ever displayed).
const FALLBACK_CONTOUR_COLOR = '#808080';

// Default alpha for every acoustic dB-band contour (live siren contours,
// combined-mode contours, and GIS Upload/Layers contour-type layers) -
// not FEMA/EPZ/flat-GIS-layer overlays, which have their own opacities.
const DEFAULT_CONTOUR_ALPHA = 0.3;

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

    console.log(`displayContours called for siren: ${sirenName} (${sirenId})`);

    try {
        const geojson = JSON.parse(geojsonString);
        console.log(`GeoJSON parsed, features: ${geojson.features ? geojson.features.length : 'unknown'}`);

        const featuresByLevel = groupContourFeaturesByLevel(geojson);

        // Create a separate data layer for EACH contour level
        Object.keys(featuresByLevel).forEach(function(level) {
            const levelNum = parseFloat(level); // key was set from a valid parseFloat above
            
            // Create a new data layer for this specific level
            const dataLayer = new google.maps.Data();
            
            // Add only this level's features
            dataLayer.addGeoJson({
                type: 'FeatureCollection',
                features: featuresByLevel[level]
            });
            
            // Set styling BEFORE attaching to map.
            // Color comes from the GeoJSON itself (embedded by ContourLogic.py
            // from the level/color pairs the user chose), not recomputed here.
            const color = featuresByLevel[level][0].properties.COLOR || FALLBACK_CONTOUR_COLOR;
            dataLayer.setStyle({
                fillColor: color,
                strokeWeight: 1,
                strokeColor: color,
                fillOpacity: DEFAULT_CONTOUR_ALPHA,
                strokeOpacity: DEFAULT_CONTOUR_ALPHA,
                zIndex: Math.round(levelNum)
            });

            // Attach to map immediately
            dataLayer.setMap(map);

            // Store with metadata
            contourLayers.push({
                sirenId: sirenId,
                sirenName: sirenName,
                level: levelNum,
                color: color,
                layer: dataLayer,
                visible: true
            });
            
            console.log(`Created layer for ${sirenName} at ${level} dB with color ${color}`);
        });
        
        console.log(`Contours loaded successfully. Total layers: ${contourLayers.length}`);
        
        // Use multiple requestAnimationFrame calls to ensure rendering completes
        requestAnimationFrame(function() {
            requestAnimationFrame(function() {
                // Update the control dialog
                updateContourControls();
                
                // Force multiple refresh attempts
                refreshMap();
                
                // Add a delayed refresh as backup
                setTimeout(function() {
                    refreshMap();
                    console.log('Delayed map refresh executed');
                }, 100);
                
                console.log(`Rendering complete for ${sirenName}`);
            });
        });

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

/**
 * Forces the map to refresh its rendering
 * Enhanced version with multiple refresh strategies
 */
function refreshMap() {
    if (!map) {
        console.log('Cannot refresh: map not initialized');
        return;
    }
    
    console.log('Forcing map refresh...');
    
    // Strategy 1: Trigger resize event
    google.maps.event.trigger(map, 'resize');
    
    // Strategy 2: Force a slight pan to trigger redraw
    const center = map.getCenter();
    map.panBy(0, 0); // Pan by 0 pixels forces a redraw
    
    // Strategy 3: Briefly toggle zoom (commented out as it's more disruptive)
    // const currentZoom = map.getZoom();
    // map.setZoom(currentZoom + 0.0001);
    // setTimeout(() => map.setZoom(currentZoom), 10);
    
    // Strategy 4: Force idle event
    google.maps.event.trigger(map, 'idle');
    
    console.log('Map refresh completed');
}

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
    refreshMap();
}

/**
 * Renders contours in Individual mode (default behavior)
 */
function renderIndividualContours() {
    // Simply show all layers individually
    contourLayers.forEach(layerInfo => {
        if (layerInfo.visible) {
            layerInfo.layer.setMap(map);
        } else {
            layerInfo.layer.setMap(null);
        }
    });
    
    console.log('Rendered individual contours');
}

/**
 * Renders combined contours using the maximum dB value at each location
 */
function renderCombinedContoursMax() {
    console.log('Rendering combined contours (max mode)...');
    
    // First, hide all individual layers
    contourLayers.forEach(layerInfo => {
        layerInfo.layer.setMap(null);
    });
    
    // Group features by level across all sirens
    const featuresByLevel = {};
    
    contourLayers.forEach(layerInfo => {
        if (!layerInfo.visible) return; // Skip hidden sirens
        
        const level = layerInfo.level;
        if (!featuresByLevel[level]) {
            featuresByLevel[level] = [];
        }
        
        // Extract GeoJSON features from this layer
        layerInfo.layer.forEach(feature => {
            const geometry = feature.getGeometry();
            if (geometry) {
                featuresByLevel[level].push({
                    type: 'Feature',
                    geometry: geometry.toGeoJson ? geometry.toGeoJson() : geometry,
                    properties: {
                        LEVEL_DB: level,
                        COLOR: layerInfo.color,
                        mode: 'combined_max'
                    }
                });
            }
        });
    });
    
    // Create combined layers for each level
    Object.keys(featuresByLevel).forEach(level => {
        const levelNum = parseFloat(level);
        
        // Create a new data layer for this combined level
        const combinedLayer = new google.maps.Data();
        
        // Add all features for this level
        combinedLayer.addGeoJson({
            type: 'FeatureCollection',
            features: featuresByLevel[level]
        });
        
        // Set styling - color comes from the source features (see above)
        const color = featuresByLevel[level][0].properties.COLOR || FALLBACK_CONTOUR_COLOR;
        combinedLayer.setStyle({
            fillColor: color,
            strokeWeight: 1,
            strokeColor: color,
            fillOpacity: DEFAULT_CONTOUR_ALPHA,
            strokeOpacity: DEFAULT_CONTOUR_ALPHA,
            zIndex: Math.round(levelNum)
        });
        
        // Show on map
        combinedLayer.setMap(map);
        
        console.log(`Created combined layer for ${level} dB (${featuresByLevel[level].length} features)`);
    });
    
    console.log('Combined contours (max) rendering complete');
}

/**
 * Renders combined contours using energy sum (logarithmic addition of dB)
 * Note: This is a simplified version that combines at the feature level.
 * For true energy addition, you'd need to compute on a grid.
 */
function renderCombinedContoursSum() {
    console.log('Rendering combined contours (sum mode)...');
    
    // First, hide all individual layers
    contourLayers.forEach(layerInfo => {
        layerInfo.layer.setMap(null);
    });
    
    // For sum mode, we'll display all visible contours with adjusted styling
    // to indicate they're being combined. True energy addition would require
    // grid-based computation in Python.
    
    // Group by siren to show combined effect
    const visibleSirens = new Set();
    contourLayers.forEach(layerInfo => {
        if (layerInfo.visible) {
            visibleSirens.add(layerInfo.sirenId);
        }
    });
    
    console.log(`Combining contours from ${visibleSirens.size} sirens`);
    
    // Show all visible layers with slightly different opacity to indicate combination
    contourLayers.forEach(layerInfo => {
        if (layerInfo.visible) {
            const color = layerInfo.color || FALLBACK_CONTOUR_COLOR;
            layerInfo.layer.setStyle({
                fillColor: color,
                strokeWeight: 1,
                strokeColor: color,
                fillOpacity: DEFAULT_CONTOUR_ALPHA,
                strokeOpacity: DEFAULT_CONTOUR_ALPHA,
                zIndex: Math.round(layerInfo.level)
            });
            layerInfo.layer.setMap(map);
        }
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

        // --- NEW: Initialize LatLngBounds object ---
        const bounds = new google.maps.LatLngBounds();        

        // Clear map if starting over (Python handles the clearAllMarkers command explicitly)
        // Here we just add the new sirens
        
        sirenList.forEach(siren => {
            // Note: The CSV headers are mapped to the sirenData properties in Python
            addSiren(siren.lat, siren.lng, siren.name, siren.height, siren.sirenType);
            console.log('trying to add a siren')
            // Extend the bounds to include this new siren's location
            bounds.extend({ lat: siren.lat, lng: siren.lng });            
        });
        
        // Fit the map view to the bounds of the imported sirens ---
        if (!bounds.isEmpty()) {
            map.fitBounds(bounds);
            //  Check and enforce max zoom level ---
            const listener = google.maps.event.addListener(map, "idle", function() {
                // Ensure the map doesn't zoom in closer than MAX_IMPORT_ZOOM (15)
                if (map.getZoom() > 12) {
                    map.setZoom(12);
                }
                // Remove the listener immediately after running once
                google.maps.event.removeListener(listener);
            });            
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
 * Display FEMA compliant areas (for combined contours)
 * Called from Python after FEMA compliance analysis
 */
function displayFEMACompliant(geojsonString) {
    if (!map) {
        console.error("Map is not initialized. Cannot display FEMA compliant areas.");
        return;
    }
    
    console.log("Loading FEMA compliant areas for combined contour");
    window.femaOverlayLayers = [];
    try {
        const geojsonData = JSON.parse(geojsonString);
        
        if (!geojsonData.features || geojsonData.features.length === 0) {
            console.log("No FEMA compliant areas found");
            return;
        }
        
        console.log(`FEMA compliant overlay has ${geojsonData.features.length} feature(s)`);
        
        // Create data layer for compliant areas
        const dataLayer = new google.maps.Data();
        dataLayer.addGeoJson(geojsonData);
        
        // Style compliant areas with subtle green overlay
        dataLayer.setStyle(function(feature) {
            return {
                fillColor: '#00FF00',      // Green fill
                fillOpacity: 0.1,          // Very subtle
                strokeColor: '#00AA00',    // Dark green boundary
                strokeWeight: 1,           // Thin line
                strokeOpacity: 0.3,
                zIndex: 50  // Below non-compliant areas
            };
        });
        
        // Add click handler
        dataLayer.addListener('click', function(event) {
            const properties = {};
            event.feature.forEachProperty((value, key) => {
                properties[key] = value;
            });
            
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
            
            const infowindow = new google.maps.InfoWindow({
                content: infoContent,
                position: event.latLng
            });
            
            infowindow.open(map);
        });
        
        // Add to map
        dataLayer.setMap(map);
        
        // Store layer info for combined contour
        if (!window.femaOverlayLayers) {
            window.femaOverlayLayers = [];
        }
        window.femaOverlayLayers.push({
            sirenId: 'combined_compliant',
            sirenName: 'Combined (Compliant)',
            layer: dataLayer,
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
    
    console.log("Loading FEMA non-compliant areas for combined contour");
    
    try {
        const geojsonData = JSON.parse(geojsonString);
        
        if (!geojsonData.features || geojsonData.features.length === 0) {
            console.log("No FEMA non-compliant areas found");
            return;
        }
        
        console.log(`FEMA non-compliant overlay has ${geojsonData.features.length} feature(s)`);
        
        // Create data layer for non-compliant areas
        const dataLayer = new google.maps.Data();
        dataLayer.addGeoJson(geojsonData);
        
        // Style non-compliant areas with transparent white fill and solid white border
        dataLayer.setStyle(function(feature) {
            return {
                fillColor: '#545353',      // White fill
                fillOpacity: 0.4,          // 30% transparent
                strokeColor: '#FFFFFF',    // White border
                strokeWeight: 1,           // Thin line
                strokeOpacity: 1.0,        // Solid border (non-transparent)
                clickable: false,          // Don't block map clicks
                zIndex: 1000
            };
        });
        
        // Add click handler for info windows
        dataLayer.addListener('click', function(event) {
            const properties = {};
            event.feature.forEachProperty((value, key) => {
                properties[key] = value;
            });
            
            const area_m2 = properties.AREA_M2 || 0;
            const area_km2 = (area_m2 / 1e6).toFixed(2);
            const population = properties.POPULATION || 0;
            
            const infoContent = `
                <div style="font-family: Arial, sans-serif;">
                    <h3 style="margin: 0 0 10px 0; color: #d9534f;">⚠️ FEMA Non-Compliant Area</h3>
                    <p style="margin: 5px 0;"><strong>Area:</strong> ${area_m2.toLocaleString()} m² (${area_km2} km²)</p>
                    <p style="margin: 5px 0;"><strong>Population:</strong> ${population.toLocaleString()}</p>
                    <p style="margin: 5px 0; font-size: 12px; color: #666;">
                        ${properties.DESCRIPTION || 'Area not meeting FEMA siren coverage requirements'}
                    </p>
                </div>
            `;
            
            const infowindow = new google.maps.InfoWindow({
                content: infoContent,
                position: event.latLng
            });
            
            infowindow.open(map);
        });
        
        // Add to map
        dataLayer.setMap(map);
        
        // Store layer info for combined contour
        if (!window.femaOverlayLayers) {
            window.femaOverlayLayers = [];
        }
        
        window.femaOverlayLayers.push({
            sirenId: 'combined_noncompliant',
            sirenName: 'Combined (Non-Compliant)',
            layer: dataLayer,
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
    
    if (!window.epzBoundaryPolygon) {
        console.warn("No EPZ boundary loaded to toggle");
        return;
    }
    
    // Simply show or hide the polygon
    if (isVisible) {
        window.epzBoundaryPolygon.setMap(map);
    } else {
        window.epzBoundaryPolygon.setMap(null);
    }
    
    console.log("EPZ boundary visibility set to:", isVisible);
}

/**
 * Toggle FEMA compliance overlay visibility
 * Called from Python when the FEMA overlay checkbox is toggled
 */
function toggleFEMAOverlay(isVisible) {
    if (!map) {
        console.error("Map not initialized");
        return;
    }

    if (!window.femaOverlayLayers || window.femaOverlayLayers.length === 0) {
        console.warn("No FEMA overlay layers loaded to toggle");
        return;
    }

    window.femaOverlayLayers.forEach(function(entry) {
        entry.layer.setMap(isVisible ? map : null);
        entry.visible = isVisible;
    });

    console.log("FEMA overlay visibility set to:", isVisible);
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
    
    try {
        // Remove existing EPZ boundary if present
        if (window.epzBoundaryPolygon) {
            window.epzBoundaryPolygon.setMap(null);
            window.epzBoundaryPolygon = null;
        }
        
        // Parse the GeoJSON
        const geojsonData = JSON.parse(geojsonStr);
        
        if (!geojsonData.features || geojsonData.features.length === 0) {
            console.error("No features in EPZ GeoJSON");
            return;
        }
        
        // Get the first feature's geometry
        const geometry = geojsonData.features[0].geometry;
        
        // Convert GeoJSON coordinates to Google Maps format
        let paths = [];
        
        if (geometry.type === 'Polygon') {
            // Single polygon - take the outer ring (first array)
            paths = geometry.coordinates[0].map(coord => ({
                lat: coord[1],
                lng: coord[0]
            }));
        } else if (geometry.type === 'MultiPolygon') {
            // MultiPolygon - take the first polygon's outer ring
            paths = geometry.coordinates[0][0].map(coord => ({
                lat: coord[1],
                lng: coord[0]
            }));
        }
        
        if (paths.length === 0) {
            console.error("Could not extract coordinates from EPZ geometry");
            return;
        }
        
        // Create polygon with non-clickable property
        window.epzBoundaryPolygon = new google.maps.Polygon({
            paths: paths,
            strokeColor: '#FF6600',     // Darker orange border
            strokeWeight: 3,            // Thick border
            strokeOpacity: 0.8,
            fillColor: '#FFA500',       // Orange fill
            fillOpacity: 0.15,          // Semi-transparent
            clickable: false,           // CRITICAL: Don't block mouse events!
            zIndex: 1000,               // Above contours
            map: map
        });
        
        // Fit map to show the boundary
        const bounds = new google.maps.LatLngBounds();
        paths.forEach(point => {
            bounds.extend(point);
        });
        
        if (!bounds.isEmpty()) {
            map.fitBounds(bounds);
        }
        
        // Store reference for toggling
        epzBoundaryLayer = window.epzBoundaryPolygon;
        
        console.log("EPZ boundary displayed successfully (as Polygon)");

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

    try {
        const geojson = JSON.parse(geojsonStr);
        const styleInfo = JSON.parse(styleInfoStr);

        if (styleInfo.type === 'contour') {
            const featuresByLevel = groupContourFeaturesByLevel(geojson);
            const dataLayers = [];

            Object.keys(featuresByLevel).forEach(function(level) {
                const levelNum = parseFloat(level);
                const dataLayer = new google.maps.Data();
                dataLayer.addGeoJson({ type: 'FeatureCollection', features: featuresByLevel[level] });
                const color = featuresByLevel[level][0].properties.COLOR || FALLBACK_CONTOUR_COLOR;
                dataLayer.setStyle({
                    fillColor: color,
                    strokeWeight: 1,
                    strokeColor: color,
                    fillOpacity: DEFAULT_CONTOUR_ALPHA,
                    strokeOpacity: DEFAULT_CONTOUR_ALPHA,
                    zIndex: Math.round(levelNum)
                });
                dataLayer.setMap(map);
                dataLayers.push(dataLayer);
            });

            window.gisLayers[id] = { type: 'contour', dataLayers: dataLayers };
            console.log(`GIS contour layer "${name}" displayed (${dataLayers.length} level(s))`);

        } else {
            // Flat type: single polygon, single color - same rendering the
            // old ambient-region-only path used.
            if (!geojson.features || geojson.features.length === 0) {
                console.error("No features in GIS layer GeoJSON");
                return;
            }

            const geometry = geojson.features[0].geometry;
            let paths = [];
            if (geometry.type === 'Polygon') {
                paths = geometry.coordinates[0].map(coord => ({ lat: coord[1], lng: coord[0] }));
            } else if (geometry.type === 'MultiPolygon') {
                paths = geometry.coordinates[0][0].map(coord => ({ lat: coord[1], lng: coord[0] }));
            }

            if (paths.length === 0) {
                console.error("Could not extract coordinates from GIS layer geometry");
                return;
            }

            const color = styleInfo.color || '#3388ff';
            const polygon = new google.maps.Polygon({
                paths: paths,
                strokeColor: color,
                strokeWeight: 3,
                strokeOpacity: 0.8,
                fillColor: color,
                fillOpacity: 0.2,
                clickable: true,
                zIndex: 900,
                map: map
            });

            const infoText = (styleInfo.value !== undefined && styleInfo.value !== null)
                ? `<strong>${name}</strong><br>Value: ${styleInfo.value}`
                : `<strong>${name}</strong>`;
            const infoWindow = new google.maps.InfoWindow({ content: infoText });

            polygon.addListener('click', (event) => {
                infoWindow.setPosition(event.latLng);
                infoWindow.open(map);
            });

            window.gisLayers[id] = { type: 'flat', polygon: polygon, infoWindow: infoWindow };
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
        entry.dataLayers.forEach(layer => layer.setMap(null));
    } else {
        entry.polygon.setMap(null);
        entry.infoWindow.close();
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

    if (entry.type === 'contour') {
        entry.dataLayers.forEach(layer => layer.setMap(isVisible ? map : null));
    } else {
        entry.polygon.setMap(isVisible ? map : null);
    }

    console.log(`GIS layer ${id} visibility set to:`, isVisible);
}