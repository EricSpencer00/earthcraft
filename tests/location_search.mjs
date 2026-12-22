import assert from 'node:assert/strict';
import {parseCoordinates} from '../dashboard/location-search.mjs';
assert.deepEqual(parseCoordinates('41.89, -87.62').coordinates,[-87.62,41.89]);
assert.equal(parseCoordinates('Paris'),null);
for(const query of ['91, 0','0, -181'])assert.throws(()=>parseCoordinates(query));
console.log('location search passed');
