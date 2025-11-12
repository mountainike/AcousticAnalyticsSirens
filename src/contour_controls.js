// ========================================
// CONTOUR CONTROLS MODULE
// Manages the floating dialog for contour visibility
// ========================================

let contourControlDialog = null;
let contourVisibilityState = {}; // Stores visibility state for each siren/level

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
    
    // Remove each layer from the map
    contourLayers.forEach(function(layerInfo) {
        layerInfo.layer.setMap(null);
    });
    
    // Clear the array
    const removedCount = contourLayers.length;
    contourLayers = [];
    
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
        siren.levels.forEach(function(level) {
            const levelDiv = document.createElement('div');
            levelDiv.style.marginBottom = '3px';
            
            const levelCheckbox = document.createElement('input');
            levelCheckbox.type = 'checkbox';
            levelCheckbox.id = `contour-${siren.sirenId}-${level}`;
            levelCheckbox.checked = true; // Default to visible
            levelCheckbox.style.marginRight = '8px';
            
            // Get color for this level
            const color = getColorForLevel(level);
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
    contourLayers.forEach(function(layerInfo) {
        if (layerInfo.sirenId === sirenId) {
            layerInfo.layer.setMap(isVisible ? map : null);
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
}

/**
 * Toggles visibility of a specific contour level for a siren
 */
function toggleContourVisibility(sirenId, level, isVisible) {
    console.log(`toggleContourVisibility: ${sirenId}, level: ${level}, visible: ${isVisible}`);
    
    let toggledCount = 0;
    
    // Find and toggle the specific layer
    contourLayers.forEach(function(layerInfo) {
        if (layerInfo.sirenId === sirenId && layerInfo.level === level) {
            layerInfo.layer.setMap(isVisible ? map : null);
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
 * Gets the color for a given dB level (matches map styling)
 */
function getColorForLevel(level) {
    if (level >= 120) return '#8B0000';
    if (level >= 100) return '#FF0000';
    if (level >= 90) return '#FF4500';
    if (level >= 80) return '#FFA500';
    if (level >= 70) return '#FFD700';
    if (level >= 60) return '#FFFF00';
    if (level >= 50) return '#00FF00';
    if (level >= 40) return '#00CED1';
    return '#0000FF';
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