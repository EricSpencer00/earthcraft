"""The live view of a browser build gets the ground, roads, buildings, trees and chunk counts as the generator makes
them, and watching changes no output byte."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import nbtlib as n
import numpy as np
from pyproj import Transformer

import atlas_canopy
import browser_build
import material_router
import metric_world
import region_pack
import world_templates

ROOT = Path(__file__).resolve().parents[1]
SIZE = 64
FRAME = {'crs': 'EPSG:32610', 'west': 550_000, 'north': 4_180_000, 'vertical_offset_m': 62,
         'dimension_min_y': -64, 'dimension_height': 1024}


class WatchTest(unittest.TestCase):
  def test_each_stage_on_a_two_metre_grid(self):
      sent = []
      observe = browser_build.watcher(lambda name, meta, data: sent.append((name, meta, data)))
      ground = np.arange(16, dtype=np.int32).reshape(4, 4)
      surface = np.full((4, 4), metric_world.BLOCK['grass_block'], np.uint8)
      water = np.full((4, 4), np.nan)
      water[0, 0] = 30.4
      observe('ground', ground=ground, surface=surface, water=water)
      mask = np.zeros((4, 4), bool)
      mask[2:, 2:] = True
      observe('buildings', buildings=[{'mask': mask, 'high': 40, 'block': metric_world.BLOCK['bricks']}])
      leaf = metric_world.LEAF_CODES[0]
      observe('trees', cells=np.array([[1, 50, 3]]), codes=np.array([leaf], np.uint8), count=1)
      observe('chunks', done=1, total=4)
      assert [name for name, *_ in sent] == ['ground', 'buildings', 'trees', 'chunks']
      name, meta, data = sent[0]
      assert meta['size'] == 2 and meta['cell'] == 2 and meta['palette'] == metric_world.PALETTE
      top = np.frombuffer(data[:8], np.int16).reshape(2, 2)
      wet = np.frombuffer(data[8:16], np.int16).reshape(2, 2)
      assert top.tolist() == [[5, 7], [13, 15]] and wet[0, 0] == 30 and wet[1, 1] == -32768
      roof = np.frombuffer(sent[1][2][:8], np.int16).reshape(2, 2)
      assert roof.tolist() == [[0, 0], [0, 40]]
      trees = sent[2]
      assert trees[1] == {'size': 2, 'count': 1} and np.frombuffer(trees[2][:8], np.int16).reshape(2, 2)[1, 0] == 50
      assert sent[3][1] == {'done': 1, 'total': 4}

  def test_roads_keep_their_main_class_and_count_only_what_is_still_road(self):
      sent = []
      observe = browser_build.watcher(lambda name, meta, data: sent.append((name, meta, data)))
      cells = np.zeros((4, 4), np.int32)
      cells[0], cells[1], cells[3, 3] = 1, 2, 3
      observe('roads', cells=cells, kinds=['footway', 'primary_link', 'residential', 'service'])  # the 4th is covered
      observe('roads', cells=np.zeros((4, 4), np.int32), kinds=['residential'])
      observe('roads', cells=np.zeros((4, 4), np.int32), kinds=[])
      assert [(name, meta) for name, meta, _ in sent] == [('roads', {'size': 2, 'count': 3})]
      assert np.frombuffer(sent[0][2], np.uint8).reshape(2, 2).tolist() == [[3, 3], [0, 2]]


def templates(root):
  """The smallest world templates a build accepts: one published chunk, an empty level and a height datapack."""
  chunk, height = root / world_templates.CHUNK_TEMPLATE, root / world_templates.HEIGHT_TEMPLATE
  (chunk / 'region').mkdir(parents=True)
  height.mkdir(parents=True)
  packed = ROOT / 'tests/fixtures/gateway/water-tower-clean-r.0.0.mcp'
  (chunk / 'region/r.0.0.mca').write_bytes(region_pack.unpack(packed.read_bytes()))
  overworld = n.Compound({'generator': n.Compound({'settings': n.Compound({})})})
  n.File({'Data': n.Compound({'WorldGenSettings': n.Compound({'dimensions': n.Compound({
      'minecraft:overworld': overworld})})})}, gzipped=True).save(chunk / 'level.dat')
  (height / 'pack.mcmeta').write_text('{}')
  (height / 'overworld.json').write_text('{}')


def way(way_id, tags, local, closed=False):
  xs, zs = np.asarray(local, float).T
  lon, lat = Transformer.from_crs(FRAME['crs'], 4326, always_xy=True).transform(xs + FRAME['west'], FRAME['north'] - zs)
  return {'id': way_id, 'tags': tags, 'closed': closed, 'coordinates': list(zip(lon.tolist(), lat.tolist()))}


def tile_source(root):
  """A 64 m tile with sloping ground, two crossing roads, a house and two trees."""
  root.mkdir()
  elevation = np.add.outer(np.arange(SIZE), np.arange(SIZE)).astype(np.float32) / 16
  np.savez(root / 'rasters.npz', elevation=elevation, cover=np.full((SIZE, SIZE), 30, np.uint8))
  house = [(10, 10), (22, 10), (22, 20), (10, 20), (10, 10)]
  (root / 'osm-ways.json').write_text(json.dumps([
      way(1, {'highway': 'primary', 'width': '8'}, [(0, 32), (64, 32)]),
      way(2, {'highway': 'residential', 'width': '5'}, [(40, 0), (40, 64)]),
      way(3, {'highway': 'residential'}, [(50, 0), (50, 64)]),  # no width: the generator lays no road
      way(4, {'building': 'yes', 'height': '9'}, house, closed=True)]))
  (root / 'cook-buildings-2022.json').write_text('{"features": []}')
  np.savez(root / 'canopy-trees.npz', col=np.array([12, 55]), row=np.array([50, 55]), shape=np.array([0, 1]),
           radius_dm=np.array([30, 25]), height=np.array([9, 8]), seed=np.array([1, 2]))
  (root / 'sources.json').write_text(json.dumps({
      'crs': FRAME['crs'], 'west': FRAME['west'], 'north': FRAME['north'], 'size': SIZE,
      'building_source_kind': 'osm-presentation', 'presentation_estimates_sha256': 'test',
      'estimated_attribute_ways': 0, 'unclassified_ground_policy': 'test',
      'canopy': {'source': 'test', 'version': atlas_canopy.VERSION}}))


class ObserveOnlyTest(unittest.TestCase):
  def setUp(self):
      tmp = tempfile.TemporaryDirectory()
      self.addCleanup(tmp.cleanup)
      self.root = Path(tmp.name)
      templates(self.root / 'templates')
      tile_source(self.root / 'source')
      colours = material_router.read_palette(ROOT / 'dashboard/py/texture-palette.json')
      for patch in (mock.patch.dict(os.environ, EARTHCRAFT_WORLD_TEMPLATES=str(self.root / 'templates')),
                    mock.patch.object(material_router, '_palette', lambda: dict(colours)),
                    mock.patch.object(metric_world, 'check_output_capacity')):
          patch.start()
          self.addCleanup(patch.stop)

  def build(self, name, observe):
      """{file: bytes} of the world built with this observer."""
      world = self.root / name / 'world'
      world.parent.mkdir()
      with mock.patch.object(metric_world, 'observe', observe), mock.patch('builtins.print'):
          metric_world.build(self.root / 'source', world, world_frame=FRAME)
      files = {str(path.relative_to(world)): path.read_bytes() for path in sorted(world.rglob('*'))
               if path.is_file() and path.suffix in ('.mca', '.json', '.npy')}
      assert any(name.endswith('.mca') for name in files)
      return files

  def test_a_watched_build_writes_the_same_bytes(self):
      sent = []
      plain = self.build('plain', None)
      watched = self.build('watched', browser_build.watcher(lambda name, meta, data: sent.append((name, meta, data))))
      self.assertEqual([name for name, *_ in sent][:4], ['ground', 'roads', 'buildings', 'trees'])
      self.assertEqual([name for name, *_ in sent][4:], ['chunks'] * 4)
      self.assertEqual(sorted(plain), sorted(watched))
      self.assertEqual([name for name in plain if plain[name] != watched[name]], [])
      _, meta, data = sent[1]
      self.assertEqual(meta, {'size': 32, 'count': 2})
      roads = np.frombuffer(data, np.uint8).reshape(32, 32)
      self.assertEqual((roads[16, 2], roads[2, 20], roads[2, 2], roads[2, 25]), (3, 2, 0, 0))
      self.assertEqual(sent[3][1]['count'], 2)

  def test_the_comparison_catches_an_observer_that_touches_the_build(self):
      def meddle(stage, **values):
          if stage == 'ground':
              values['surface'][40, 5] = metric_world.BLOCK['bricks']
      plain, touched = self.build('plain', None), self.build('touched', meddle)
      self.assertNotEqual([plain[name] for name in plain if name.endswith('.mca')],
                          [touched[name] for name in touched if name.endswith('.mca')])
