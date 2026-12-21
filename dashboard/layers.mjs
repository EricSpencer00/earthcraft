// Dataset roots, one name each (scripts/layers.py holds the same values; tests/test_layers.py checks).
export const CHICAGO='tiles/v2';
export const EARTH='tiles/atlas/v3/ec1';
export const EARTH_LEDGER=`${EARTH}/ledger.json`;
export const EARTH_BREADTH=`${EARTH}/breadth-ledger.json`;
export const EARTH_V4='tiles/atlas/v4/ec1';   // batch archives bBBBB/cCCCC/part-NNNNN.zip + index.json (issue #157)
export const LAKE='lake/v1';
export const LEGACY='tiles/v1';
// Atlas tile commit titles: 'Generate <page root>: <n> tile(s) <ids>'. The old Chicago layer's commits do not match.
export const COMMIT=/^Generate (tiles\/atlas\/v3\/ec1\/b\d{4}\/c\d{4}): (\d+) tile\(s\) (.+?)(?:: batch|$)/;
