// Coordinates typed into the search box (WGS84, latitude first).
export function parseCoordinates(query) {
  const match = query.trim().match(/^([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)$/);
  if (!match) return null;
  const latitude = Number(match[1]), longitude = Number(match[2]);
  if (Math.abs(latitude) > 90 || Math.abs(longitude) > 180) throw new Error('Latitude must be −90 to 90; longitude must be −180 to 180.');
  return {name: `${latitude}, ${longitude}`, coordinates: [longitude, latitude]};
}
