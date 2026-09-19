// ========================================
// CONTOUR CONTROLS MODULE
// Manages the floating dialog for contour visibility
// ========================================

let contourControlDialog = null;
let contourVisibilityState = {}; // Stores visibility state for each siren/level
let femaOverlayLayers = []; // Stores FEMA overlay layers

/**
 * Creates and shows the floating contour control dialog
 */
function createContourControlDialog() {
    // Check if dialog already exists AND is in the DOM
    if (contourControlDialog && document.body.contains(contourControlDialog)) {
        contourControlDialog.style.display = 'flex';
        console.log("Dialog already exists, showing it");
        return;
    }
    
    // If contourControlDialog exists but is not in DOM, clear the reference
    if (contourControlDialog) {
        console.log("Dialog reference exists but not in DOM, recreating");
        contourControlDialog = null;
    }
    
    console.log("Creating new contour control dialog");
    
    // Create the dialog container
    contourControlDialog = document.createElement('div');
    contourControlDialog.id = 'contour-control-dialog';
    contourControlDialog.style.cssText = `
        position: fixed;
        top: 100px;
        right: 20px;
        width: 180px;
        max-height: 500px;
        background: white;
        border: 2px solid #333;
        border-radius: 8px;
        box-shadow: 0 4px 6px rgba(0,0,0,0.3);
        z-index: 1000;
        font-family: Arial, sans-serif;
        overflow: hidden;
        display: flex;
        flex-direction: column;
    `;
    
    // Create header
    const header = document.createElement('div');
    header.style.cssText = `
        background: #4A90E2;
        color: white;
        padding: 10px;
        font-weight: bold;
        display: flex;
        justify-content: space-between;
        align-items: center;
        cursor: move;
    `;
    header.innerHTML = `
        <span>Contour Controls</span>
        <button id="close-contour-dialog" style="
            background: transparent;
            border: none;
            color: white;
            font-size: 20px;
            cursor: pointer;
            padding: 0 5px;
        ">×</button>
    `;
    
    // Create scrollable content area
    const content = document.createElement('div');
    content.id = 'contour-control-content';
    content.style.cssText = `
        padding: 10px;
        overflow-y: auto;
        flex-grow: 1;
    `;
    
    // Create footer with export button
    const footer = document.createElement('div');
    footer.style.cssText = `
        padding: 10px;
        border-top: 1px solid #ddd;
        background: #f9f9f9;
    `;

    const exportBtn = document.createElement('button');
    exportBtn.textContent = 'Export Contours';
    exportBtn.style.cssText = `
        width: 100%;
        padding: 8px;
        background: #4A90E2;
        color: white;
        border: none;
        border-radius: 4px;
        cursor: pointer;
        font-weight: bold;
    `;

    exportBtn.addEventListener('click', function() {
        // Call Python to open save dialog
        pyqtBridge.exportContours();
    });

    exportBtn.addEventListener('mouseenter', function() {
        this.style.background = '#357ABD';
    });

    exportBtn.addEventListener('mouseleave', function() {
        this.style.background = '#4A90E2';
    });

    footer.appendChild(exportBtn);

    // Assemble dialog
    contourControlDialog.appendChild(header);
    contourControlDialog.appendChild(content);
    contourControlDialog.appendChild(footer);    
    document.body.appendChild(contourControlDialog);
    
    // Make dialog draggable
    makeDialogDraggable(contourControlDialog, header);
    
    // Close button functionality with warning
    document.getElementById('close-contour-dialog').addEventListener('click', function() {
        showCloseWarningDialog();
    });
    
    console.log('Contour control dialog created');
}

/**
 * Shows a warning dialog when user attempts to close the contour controls
 */
function showCloseWarningDialog() {
    // Create modal overlay
    const overlay = document.createElement('div');
    overlay.style.cssText = `
        position: fixed;
        top: 0;
        left: 0;
        width: 100%;
        height: 100%;
        background: rgba(0, 0, 0, 0.5);
        z-index: 2000;
        display: flex;
        justify-content: center;
        align-items: center;
    `;
    
    // Create warning dialog
    const warningDialog = document.createElement('div');
    warningDialog.style.cssText = `
        background: white;
        padding: 20px;
        border-radius: 8px;
        box-shadow: 0 4px 12px rgba(0,0,0,0.5);
        max-width: 400px;
        font-family: Arial, sans-serif;
    `;
    
    // Warning content
    warningDialog.innerHTML = `
        <div style="margin-bottom: 15px;">
            <div style="color: #d9534f; font-size: 24px; margin-bottom: 10px;">⚠️ Warning</div>
            <p style="margin: 0; color: #333; line-height: 1.5;">
                Closing this dialog will remove all contours from the map. 
                This action cannot be undone.
            </p>
        </div>
        <div style="display: flex; justify-content: flex-end; gap: 10px;">
            <button id="cancel-close" style="
                padding: 8px 16px;
                background: #6c757d;
                color: white;
                border: none;
                border-radius: 4px;
                cursor: pointer;
                font-weight: bold;
            ">Cancel</button>
            <button id="confirm-close" style="
                padding: 8px 16px;
                background: #d9534f;
                color: white;
                border: none;
                border-radius: 4px;
                cursor: pointer;
                font-weight: bold;
            ">Remove All Contours</button>
        </div>
    `;
    
    overlay.appendChild(warningDialog);
    document.body.appendChild(overlay);
    
    // Button hover effects
    const cancelBtn = document.getElementById('cancel-close');
    const confirmBtn = document.getElementById('confirm-close');
    
    cancelBtn.addEventListener('mouseenter', function() {
        this.style.background = '#5a6268';
    });
    cancelBtn.addEventListener('mouseleave', function() {
        this.style.background = '#6c757d';
    });
    
    confirmBtn.addEventListener('mouseenter', function() {
        this.style.background = '#c9302c';
    });
    confirmBtn.addEventListener('mouseleave', function() {
        this.style.background = '#d9534f';
    });
    
    // Cancel button - just close the warning dialog
    cancelBtn.addEventListener('click', function() {
        document.body.removeChild(overlay);
    });
    
    // Confirm button - remove all contours and close everything
    confirmBtn.addEventListener('click', function() {
        removeAllContours();
        document.body.removeChild(overlay);
        contourControlDialog.style.display = 'none';
    });
    
    // Click outside to cancel
    overlay.addEventListener('click', function(e) {
        if (e.target === overlay) {
            document.body.removeChild(overlay);
        }
    });
}

/**
 * Removes all contours from the map and clears the contour layers array
 */
function removeAllContours() {
    console.log(`Removing all contours. Total layers to remove: ${contourLayers.length}`);

    // Remove each level's source + fill/line layers, plus any synthetic
    // combined-mode layers (see map_logic.js's removeContourLevelLayer/
    // clearCombinedModeLayers - shared globals, both files run in the
    // same page scope).
    contourLayers.forEach(function(layerInfo) {
        removeContourLevelLayer(layerInfo.sourceId, layerInfo.fillLayerId, layerInfo.lineLayerId);
    });
    clearCombinedModeLayers();

    // Clear the array
    const removedCount = contourLayers.length;
    contourLayers = [];
    removeAllFEMAOverlays();
    
    console.log(`Successfully removed ${removedCount} contour layers from map`);
    
    // Remove the dialog from the DOM completely so it can be recreated fresh next time
    if (contourControlDialog) {
        if (contourControlDialog.parentNode) {
            contourControlDialog.parentNode.removeChild(contourControlDialog);
            console.log('Contour control dialog removed from DOM');
        }
        contourControlDialog = null;
    }
    
    // Optionally notify Python backend
    if (pyqtBridge && pyqtBridge.contoursCleared) {
        pyqtBridge.contoursCleared();
    }
}

/**
 * Makes a dialog draggable by its header
 */
function makeDialogDraggable(dialog, header) {
    let isDragging = false;
    let currentX;
    let currentY;
    let initialX;
    let initialY;
    
    header.addEventListener('mousedown', function(e) {
        isDragging = true;
        initialX = e.clientX - dialog.offsetLeft;
        initialY = e.clientY - dialog.offsetTop;
    });
    
    document.addEventListener('mousemove', function(e) {
        if (isDragging) {
            e.preventDefault();
            currentX = e.clientX - initialX;
            currentY = e.clientY - initialY;
            dialog.style.left = currentX + 'px';
            dialog.style.top = currentY + 'px';
            dialog.style.right = 'auto'; // Remove right positioning when dragging
        }
    });
    
    document.addEventListener('mouseup', function() {
        isDragging = false;
    });
}

/**
 * Updates the contour control tree with current sirens and levels
 */
function updateContourControlTree(sirenContourData) {
    if (!contourControlDialog) {
        createContourControlDialog();
    }
    
    // Make sure dialog is visible when updating
    contourControlDialog.style.display = 'flex';
    
    const content = document.getElementById('contour-control-content');
    content.innerHTML = ''; // Clear existing content
    
    // Create tree structure
    sirenContourData.forEach(function(siren) {
        // Siren container
        const sirenDiv = document.createElement('div');
        sirenDiv.style.marginBottom = '15px';
        
        // Siren header with checkbox
        const sirenHeader = document.createElement('div');
        sirenHeader.style.cssText = `
            font-weight: bold;
            margin-bottom: 5px;
            padding: 5px;
            background: #f0f0f0;
            border-radius: 4px;
            user-select: none;
        `;
        
        const sirenCheckbox = document.createElement('input');
        sirenCheckbox.type = 'checkbox';
        sirenCheckbox.id = `siren-${siren.sirenId}`;
        sirenCheckbox.checked = true; // Default to visible
        sirenCheckbox.style.marginRight = '8px';
        
        // FIXED: Prevent event bubbling
        sirenCheckbox.addEventListener('change', function(e) {
            e.stopPropagation(); // Prevent bubbling
            toggleSirenVisibility(siren.sirenId, this.checked);
        });
        
        const sirenLabel = document.createElement('span');
        sirenLabel.textContent = siren.sirenName;
        sirenLabel.style.cursor = 'pointer';
        
        // FIXED: Click label to toggle checkbox
        sirenLabel.addEventListener('click', function(e) {
            e.stopPropagation();
            sirenCheckbox.checked = !sirenCheckbox.checked;
            toggleSirenVisibility(siren.sirenId, sirenCheckbox.checked);
        });
        
        sirenHeader.appendChild(sirenCheckbox);
        sirenHeader.appendChild(sirenLabel);
        
        // Levels container (indented)
        const levelsDiv = document.createElement('div');
        levelsDiv.style.cssText = `
            margin-left: 25px;
            margin-top: 5px;
        `;
        siren.levels.reverse();

        // Create checkbox for each level
        siren.levels.forEach(function(entry) {
            const level = entry.level;
            const color = entry.color;

            const levelDiv = document.createElement('div');
            levelDiv.style.marginBottom = '3px';

            const levelCheckbox = document.createElement('input');
            levelCheckbox.type = 'checkbox';
            levelCheckbox.id = `contour-${siren.sirenId}-${level}`;
            levelCheckbox.checked = true; // Default to visible
            levelCheckbox.style.marginRight = '8px';

            const colorBox = document.createElement('span');
            colorBox.style.cssText = `
                display: inline-block;
                width: 20px;
                height: 12px;
                background-color: ${color};
                border: 1px solid #333;
                margin-right: 5px;
                vertical-align: middle;
            `;
            
            // FIXED: Prevent event bubbling
            levelCheckbox.addEventListener('change', function(e) {
                e.stopPropagation(); // Prevent bubbling
                toggleContourVisibility(siren.sirenId, level, this.checked);
            });
            
            const levelLabel = document.createElement('span');
            levelLabel.textContent = `${level} dBC`;
            levelLabel.style.cursor = 'pointer';
            
            // FIXED: Click label to toggle checkbox
            levelLabel.addEventListener('click', function(e) {
                e.stopPropagation();
                levelCheckbox.checked = !levelCheckbox.checked;
                toggleContourVisibility(siren.sirenId, level, levelCheckbox.checked);
            });
            
            levelDiv.appendChild(levelCheckbox);
            levelDiv.appendChild(colorBox);
            levelDiv.appendChild(levelLabel);
            
            levelsDiv.appendChild(levelDiv);
        });
        
        sirenDiv.appendChild(sirenHeader);
        sirenDiv.appendChild(levelsDiv);
        // addFEMAOverlayControl(sirenDiv, siren);
        content.appendChild(sirenDiv);
    });
    
    console.log(`Updated contour control tree with ${sirenContourData.length} sirens`);
}

/**
 * Toggles visibility of all contours for a specific siren
 */
function toggleSirenVisibility(sirenId, isVisible) {
    console.log(`toggleSirenVisibility: ${sirenId}, visible: ${isVisible}`);
    
    let toggledCount = 0;
    
    // Toggle all layers for this siren
    const visibility = isVisible ? 'visible' : 'none';
    contourLayers.forEach(function(layerInfo) {
        if (layerInfo.sirenId === sirenId) {
            map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', visibility);
            map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', visibility);
            layerInfo.visible = isVisible;
            toggledCount++;
        }
    });
    
    console.log(`Toggled ${toggledCount} layers for siren ${sirenId}`);
    
    // Update all level checkboxes for this siren
    const levelCheckboxes = document.querySelectorAll(`input[id^="contour-${sirenId}-"]`);
    levelCheckboxes.forEach(function(checkbox) {
        checkbox.checked = isVisible;
    });

    //  Also toggle FEMA overlay for this siren
    const femaCheckbox = document.getElementById(`fema-${sirenId}`);
    if (femaCheckbox) {
        femaCheckbox.checked = isVisible;
        toggleFEMAOverlay(sirenId, isVisible);
}
}

/**
 * Toggles visibility of a specific contour level for a siren
 */
function toggleContourVisibility(sirenId, level, isVisible) {
    console.log(`toggleContourVisibility: ${sirenId}, level: ${level}, visible: ${isVisible}`);
    
    let toggledCount = 0;
    
    // Find and toggle the specific layer
    const visibility = isVisible ? 'visible' : 'none';
    contourLayers.forEach(function(layerInfo) {
        if (layerInfo.sirenId === sirenId && layerInfo.level === level) {
            map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', visibility);
            map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', visibility);
            layerInfo.visible = isVisible;
            toggledCount++;
        }
    });
    
    console.log(`Toggled ${toggledCount} layers for siren ${sirenId} at level ${level}`);
    
    // Update parent checkbox state
    const allLevelCheckboxes = document.querySelectorAll(`input[id^="contour-${sirenId}-"]`);
    const allChecked = Array.from(allLevelCheckboxes).every(cb => cb.checked);
    const noneChecked = Array.from(allLevelCheckboxes).every(cb => !cb.checked);
    
    const sirenCheckbox = document.getElementById(`siren-${sirenId}`);
    if (sirenCheckbox) {
        if (allChecked) {
            sirenCheckbox.checked = true;
            sirenCheckbox.indeterminate = false;
        } else if (noneChecked) {
            sirenCheckbox.checked = false;
            sirenCheckbox.indeterminate = false;
        } else {
            sirenCheckbox.indeterminate = true;
        }
    }
}

/**
 * Shows the contour control dialog
 */
function showContourControls() {
    if (!contourControlDialog) {
        createContourControlDialog();
    }
    contourControlDialog.style.display = 'flex';
}

/**
 * Hides the contour control dialog
 */
function hideContourControls() {
    if (contourControlDialog) {
        contourControlDialog.style.display = 'none';
    }
}

function addFEMAOverlayControl(sirenDiv, siren) {
    // Create FEMA control section (same indentation as levels)
    const femaDiv = document.createElement('div');
    femaDiv.style.cssText = `
        margin-left: 25px;
        margin-top: 8px;
        padding-top: 8px;
        border-top: 1px solid #ddd;
    `;
    
    const femaCheckbox = document.createElement('input');
    femaCheckbox.type = 'checkbox';
    femaCheckbox.id = `fema-${siren.sirenId}`;
    femaCheckbox.checked = true; // Default to visible
    femaCheckbox.style.marginRight = '8px';
    
    // Red warning box icon
    const warningBox = document.createElement('span');
    warningBox.style.cssText = `
        display: inline-block;
        width: 20px;
        height: 12px;
        background-color: #FF0000;
        border: 1px solid #333;
        margin-right: 5px;
        vertical-align: middle;
        position: relative;
    `;
    
    // Add white stipple pattern effect
    warningBox.innerHTML = `
        <svg width="20" height="12" style="position: absolute; top: 0; left: 0;">
            <defs>
                <pattern id="stipple-${siren.sirenId}" width="4" height="4" patternUnits="userSpaceOnUse">
                    <circle cx="2" cy="2" r="0.8" fill="white" opacity="0.5"/>
                </pattern>
            </defs>
            <rect width="20" height="12" fill="url(#stipple-${siren.sirenId})"/>
        </svg>
    `;
    
    // Checkbox change handler
    femaCheckbox.addEventListener('change', function(e) {
        e.stopPropagation();
        toggleFEMAOverlay(siren.sirenId, this.checked);
    });
    
    const femaLabel = document.createElement('span');
    femaLabel.textContent = 'FEMA Non-Compliant';
    femaLabel.style.cssText = `
        cursor: pointer;
        font-size: 12px;
        color: #d9534f;
        font-weight: 500;
    `;
    
    // Click label to toggle checkbox
    femaLabel.addEventListener('click', function(e) {
        e.stopPropagation();
        femaCheckbox.checked = !femaCheckbox.checked;
        toggleFEMAOverlay(siren.sirenId, femaCheckbox.checked);
    });
    
    // Info icon with tooltip
    const infoIcon = document.createElement('span');
    infoIcon.textContent = ' ℹ️';
    infoIcon.style.cssText = `
        cursor: help;
        font-size: 14px;
    `;
    infoIcon.title = 'Shows areas not meeting FEMA siren coverage requirements (≥60 dBC for <2000 people/sq mi, ≥70 dBC for ≥2000 people/sq mi)';
    
    femaDiv.appendChild(femaCheckbox);
    femaDiv.appendChild(warningBox);
    femaDiv.appendChild(femaLabel);
    femaDiv.appendChild(infoIcon);
    
    sirenDiv.appendChild(femaDiv);
}

/**
 * Toggles visibility of FEMA overlay for a specific siren
 */
function toggleFEMAOverlay(sirenId, isVisible) {
    console.log(`toggleFEMAOverlay: ${sirenId}, visible: ${isVisible}`);
    const visibility = isVisible ? 'visible' : 'none';

    // Search contour layers array
    femaOverlayLayers.forEach(function(layerInfo) {
        if (layerInfo.sirenId === sirenId) {
            map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', visibility);
            map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', visibility);
            layerInfo.visible = isVisible;
            console.log(`Toggled FEMA overlay for siren ${sirenId}`);
        }
    });

    // Also search FEMA compliance layers (stored separately in window.femaOverlayLayers)
    if (window.femaOverlayLayers) {
        window.femaOverlayLayers.forEach(function(layerInfo) {
            if (layerInfo.sirenId === sirenId) {
                map.setLayoutProperty(layerInfo.fillLayerId, 'visibility', visibility);
                map.setLayoutProperty(layerInfo.lineLayerId, 'visibility', visibility);
                layerInfo.visible = isVisible;
                console.log(`Toggled FEMA compliance overlay for ${sirenId}`);
            }
        });
    }
}

/**
 * Loads FEMA overlay GeoJSON for a siren
 * Called from Python after contours are generated
 */
function displayFEMAOverlay(geojsonString, sirenId, sirenName) {
    if (!map) {
        console.error("Map is not initialized. Cannot display FEMA overlay.");
        return;
    }
    
    console.log(`Loading FEMA overlay for siren: ${sirenName} (${sirenId})`);
    
    try {
        const geojsonData = JSON.parse(geojsonString);
        
        if (!geojsonData.features || geojsonData.features.length === 0) {
            console.log(`No FEMA non-compliant areas for siren ${sirenName}`);
            return;
        }
        
        console.log(`FEMA overlay has ${geojsonData.features.length} feature(s)`);
        
        // Create data layer for FEMA overlay
        const dataLayer = new google.maps.Data();
        dataLayer.addGeoJson(geojsonData);
        
        // Style the FEMA overlay
        dataLayer.setStyle(function(feature) {
            const properties = {};
            feature.forEachProperty((value, key) => {
                properties[key] = value;
            });
            
            return {
                fillColor: properties.FILL || '#FFFFFF',        // White fill
                fillOpacity: properties.FILL_OPACITY || 0.3,    // 30% opacity
                strokeColor: properties.STROKE || '#FF0000',    // Red boundary
                strokeWeight: properties.STROKE_WIDTH || 4,     // 4px bold line
                strokeOpacity: 1.0,
                zIndex: 100  // Ensure it's above contours
            };
        });
        
        // Add click handler for info
        dataLayer.addListener('click', function(event) {
            const properties = {};
            event.feature.forEachProperty((value, key) => {
                properties[key] = value;
            });
            
            const area_m2 = properties.AREA_M2 || 0;
            const area_km2 = (area_m2 / 1e6).toFixed(2);
            
            const infoContent = `
                <div style="font-family: Arial, sans-serif;">
                    <h3 style="margin: 0 0 10px 0; color: #d9534f;">⚠️ FEMA Non-Compliant Area</h3>
                    <p style="margin: 5px 0;"><strong>Siren:</strong> ${sirenName}</p>
                    <p style="margin: 5px 0;"><strong>Area:</strong> ${area_m2.toLocaleString()} m² (${area_km2} km²)</p>
                    <p style="margin: 5px 0; font-size: 12px; color: #666;">
                        ${properties.DESCRIPTION || 'Areas not meeting FEMA siren coverage requirements'}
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
        
        // Store layer info
        femaOverlayLayers.push({
            sirenId: sirenId,
            sirenName: sirenName,
            layer: dataLayer,
            visible: true
        });
        
        console.log(`FEMA overlay loaded successfully for ${sirenName}`);
        
        // Update the checkbox in the UI if it exists
        const femaCheckbox = document.getElementById(`fema-${sirenId}`);
        if (femaCheckbox) {
            femaCheckbox.checked = true;
        }
        
    } catch (e) {
        console.error(`Error displaying FEMA overlay for ${sirenName}:`, e.message);
    }
}

/**
 * Removes FEMA overlays for a specific siren
 */
function removeFEMAOverlayForSiren(sirenId) {
    femaOverlayLayers = femaOverlayLayers.filter(function(layerInfo) {
        if (layerInfo.sirenId === sirenId) {
            layerInfo.layer.setMap(null);
            console.log(`Removed FEMA overlay for siren ${sirenId}`);
            return false; // Remove from array
        }
        return true; // Keep in array
    });
}

/**
 * Removes all FEMA overlays from the map
 */
function removeAllFEMAOverlays() {
    femaOverlayLayers.forEach(function(layerInfo) {
        layerInfo.layer.setMap(null);
    });
    femaOverlayLayers = [];
    console.log("All FEMA overlays removed");
}