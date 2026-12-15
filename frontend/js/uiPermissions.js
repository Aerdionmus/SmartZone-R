export function updateFlightExportVisibility(exportButton, role, token) {
  exportButton.hidden = !token || (role !== 'admin' && role !== 'maintenance');
}
