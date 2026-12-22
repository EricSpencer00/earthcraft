// The current version of each part of an atlas page: scripts/atlas_page.py versions, pinned by
// tests/test_atlas_page.py. Plans, ledger entries and tile manifests (tile.json layers) are compared with it,
// so the site, the gateway and the builders agree on what a finished tile holds.
export const VERSIONS=Object.freeze({"canopy": "meta-wri-chm-v6-trees-1", "colour": "sentinel-2-l2a-median-1", "cover": "worldcover-2021-v200", "terrain": "filled-v2", "water": "sea-level-v2"});
// Parts missing or out of date in a plan, a ledger entry or a tile's layers; [] when current.
export const staleParts=record=>Object.keys(VERSIONS).filter(key=>record?.[key]!==VERSIONS[key]).sort();
// What a stale record lacks, in a visitor's words: trees and ground colour are what show; older terrain,
// water or land cover alone read as an older build.
export function lacking(parts){
  const seen=[parts.includes('canopy')&&'trees',parts.includes('colour')&&'ground colour'].filter(Boolean);
  return seen.length?seen:parts.length?['current terrain and water']:[];
}

// Full quality: a tile built from LiDAR or NAIP (tile.json quality is a scan grade), not the LQ lane.
export const isFull=tile=>Boolean(tile?.quality)&&tile.quality!=='LQ';
// Where USGS 3DEP LiDAR can reach, (west, south, east, north) per state: regional_point_catalog.STATE_BOXES,
// pinned by tests/test_atlas_page.py. Only there can a tile be built at full quality.
export const LIDAR_BOXES=Object.freeze({"AL":[-88.6,30.1,-84.8,35.1],"AZ":[-115.0,31.2,-109.0,37.1],"AR":[-94.7,32.9,-89.6,36.6],"CA":[-124.5,32.4,-114.1,42.1],"CO":[-109.1,36.9,-102.0,41.1],"CT":[-73.8,40.9,-71.7,42.1],"DE":[-75.8,38.4,-75.0,39.9],"FL":[-87.7,24.4,-79.9,31.0],"GA":[-85.7,30.3,-80.8,35.1],"ID":[-117.3,41.9,-111.0,49.1],"IL":[-91.6,36.9,-87.0,42.6],"IN":[-88.1,37.7,-84.7,41.8],"IA":[-96.7,40.3,-90.1,43.6],"KS":[-102.1,36.9,-94.5,40.1],"KY":[-89.6,36.4,-81.9,39.2],"LA":[-94.1,28.9,-88.8,33.1],"ME":[-71.1,43.0,-66.9,47.5],"MD":[-79.5,37.9,-75.0,39.8],"MA":[-73.6,41.2,-69.9,42.9],"MI":[-90.5,41.6,-82.1,48.3],"MN":[-97.3,43.4,-89.4,49.4],"MS":[-91.7,30.1,-88.1,35.0],"MO":[-95.8,36.0,-89.1,40.6],"MT":[-116.1,44.3,-104.0,49.0],"NE":[-104.1,40.0,-95.3,43.0],"NV":[-120.1,35.0,-114.0,42.0],"NH":[-72.6,42.7,-70.6,45.3],"NJ":[-75.6,38.9,-73.9,41.4],"NM":[-109.1,31.3,-103.0,37.0],"NY":[-79.8,40.5,-71.8,45.1],"NC":[-84.3,33.8,-75.5,36.6],"ND":[-104.1,45.9,-96.5,49.0],"OH":[-84.8,38.4,-80.5,42.0],"OK":[-103.0,33.6,-94.4,37.0],"OR":[-124.6,41.9,-116.4,46.3],"PA":[-80.6,39.7,-74.7,42.3],"RI":[-71.9,41.1,-71.1,42.1],"SC":[-83.4,32.0,-78.5,35.2],"SD":[-104.1,42.5,-96.4,45.95],"TN":[-90.4,34.9,-81.6,36.7],"TX":[-106.7,25.8,-93.5,36.5],"UT":[-114.1,37.0,-109.0,42.0],"VT":[-73.5,42.7,-71.5,45.0],"VA":[-83.7,36.5,-75.2,39.5],"WA":[-124.8,45.5,-116.9,49.0],"WV":[-82.7,37.2,-77.7,40.7],"WI":[-92.9,42.4,-86.8,47.1],"WY":[-111.1,40.9,-104.0,45.1]});
export const lidarAt=(lon,lat)=>Object.values(LIDAR_BOXES).some(([w,s,e,n])=>lon>=w&&lon<=e&&lat>=s&&lat<=n);
export const lidarOverlaps=b=>Object.values(LIDAR_BOXES).some(([w,s,e,n])=>w<b.east&&e>b.west&&s<b.north&&n>b.south);
