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
    // Check if dialog already exists
    if (contourControlDialog) {
        contourControlDialog.style.display = 'block';
            console.log("Console already exists?");

        return;
    }
    console.log("inside createContourControl");
    // Create the dialog container
    contourControlDialog = document.createElement('div');
    contourControlDialog.id = 'contour-control-dialog';
    contourControlDialog.style.cssText = `
        position: fixed;
        top: 100px;
        right: 20px;
        width: 300px;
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
    
    //Add an 'Export Contours' button to the bottom of the dialog
    //First, create the button.
    //const exportContours = document.createElement('button');
    //exportContours.textContent = 'Export Contours'; // Set the button's text
    //exportContours.classList.add('export-button'); // Add a CSS class for styling
    //exportContours.setAttribute('type', 'button'); // Set the button type


    // Assemble dialog
    contourControlDialog.appendChild(header);
    contourControlDialog.appendChild(content);
    document.body.appendChild(contourControlDialog);
    
    // Make dialog draggable
    makeDialogDraggable(contourControlDialog, header);
    
    // Close button functionality
    document.getElementById('close-contour-dialog').addEventListener('click', function() {
        contourControlDialog.style.display = 'none';
    });
    
    console.log('Contour control dialog created');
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
            levelLabel.textContent = `${level} dB`;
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
 * Toggles visibility of all contours for a specific siren
 */
function toggleSirenVisibility(sirenId, isVisible) {
    // Find all layers for this siren and toggle them
    contourLayers.forEach(function(layerInfo) {
        if (layerInfo.sirenId === sirenId) {
            layerInfo.layer.setMap(isVisible ? map : null);
        }
    });
    
    // Update all level checkboxes
    const levelCheckboxes = document.querySelectorAll(`input[id^="contour-${sirenId}-"]`);
    levelCheckboxes.forEach(function(checkbox) {
        checkbox.checked = isVisible;
    });
    
    console.log(`Toggled siren ${sirenId} visibility: ${isVisible}`);
}

/**
 * Toggles visibility of a specific contour level for a siren
 */
function toggleContourVisibility(sirenId, level, isVisible) {
    // Find the specific layer and toggle it
    contourLayers.forEach(function(layerInfo) {
        if (layerInfo.sirenId === sirenId && layerInfo.level === level) {
            layerInfo.layer.setMap(isVisible ? map : null);
        }
    });
    
    console.log(`Toggled contour ${sirenId} level ${level} visibility: ${isVisible}`);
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