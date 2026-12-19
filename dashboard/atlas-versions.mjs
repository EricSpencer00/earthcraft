// The current version of each part of an atlas page: scripts/atlas_page.py versions, pinned by
// tests/test_atlas_page.py. Plans, ledger entries and tile manifests (tile.json layers) are compared with it,
// so the site, the gateway and the builders agree on what a finished tile holds.
export const VERSIONS=Object.freeze({"canopy": "meta-wri-chm-v6-trees-1", "colour": "sentinel-2-l2a-median-1", "cover": "worldcover-2021-v200", "terrain": "filled-v1", "water": "sea-level-v2"});
// Parts missing or out of date in a plan, a ledger entry or a tile's layers; [] when current.
export const staleParts=record=>Object.keys(VERSIONS).filter(key=>record?.[key]!==VERSIONS[key]).sort();
// What a stale record lacks, in a visitor's words: trees and ground colour are what show; older terrain,
// water or land cover alone read as an older build.
export function lacking(parts){
  const seen=[parts.includes('canopy')&&'trees',parts.includes('colour')&&'ground colour'].filter(Boolean);
  return seen.length?seen:parts.length?['current terrain and water']:[];
}
