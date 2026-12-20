"""The live view of a browser build gets the ground, buildings, trees and chunk counts as the generator makes them."""
import unittest

import numpy as np

import browser_build
import metric_world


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
      observe('trees', cells=np.array([[1, 50, 3]]), codes=np.array([leaf], np.uint8))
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
      assert trees[1]['size'] == 2 and np.frombuffer(trees[2][:8], np.int16).reshape(2, 2)[1, 0] == 50
      assert sent[3][1] == {'done': 1, 'total': 4}
