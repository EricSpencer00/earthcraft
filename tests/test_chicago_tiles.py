"""Synthetic city geometry and crash/restart tests; not geographic accuracy claims."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from pyproj import Transformer
from shapely.geometry import box, mapping
from shapely.ops import transform

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from chicago_tiles import JOB_COLUMNS, Journal, _add_job_columns, tile_plan
import sqlite3
from metric_frame import tile_layout,validate_frame


FRAME={'crs':'EPSG:3857','west':0,'north':0,'vertical_offset_m':-100,
       'dimension_min_y':-64,'dimension_height':1024}


def fixture_plan():
    inverse=Transformer.from_crs(3857,4326,always_xy=True)
    geometry=box(-30,-30,30,30).difference(box(-5,-5,5,5))
    document={'type':'FeatureCollection','features':[{'type':'Feature','properties':{},
        'geometry':mapping(transform(inverse.transform,geometry))}]}
    return tile_plan(document,FRAME,tile_size=16,halo=8)


class ChicagoTileTests(unittest.TestCase):
    def test_polygon_area_grid_holes_and_replay(self):
        a=fixture_plan();b=fixture_plan()
        self.assertEqual(a,b)
        self.assertEqual(len(a['tiles']),16)
        self.assertAlmostEqual(a['city_area_m2'],3500,places=6)
        self.assertAlmostEqual(sum(t['city_area_m2'] for t in a['tiles']),3500,places=6)
        self.assertFalse(a['playable_city'])
        self.assertEqual(a['appearance_tiles_verified'],0)
        for t in a['tiles']:
            self.assertEqual(t['world_offset_xz'],[t['tx']*16,t['tz']*16])
            self.assertEqual(t['source_bounds'],[t['west']-8,t['north']-24,t['west']+24,t['north']+8])

    def test_single_vertical_reference_and_alignment_validation(self):
        meta={'crs':FRAME['crs'],'size':16,'west':-32,'north':16}
        low=np.full((16,16),164.2);high=low+12
        a=tile_layout(meta,low,FRAME);b=tile_layout(meta,high,FRAME)
        self.assertEqual(a[0],b[0]);self.assertEqual(a[3],[-32,-16])
        np.testing.assert_array_equal(b[1]-a[1],12)
        for key,value in [('west',-31),('crs','EPSG:4326'),('size',17)]:
            bad=dict(meta);bad[key]=value
            with self.assertRaises(ValueError):tile_layout(bad,low,FRAME)
        for elevation in [low*np.nan,low+2000,low-2000]:
            with self.assertRaises(ValueError):tile_layout(meta,elevation,FRAME)
        with self.assertRaises(ValueError):tile_layout(meta,low,FRAME,2000)
        for crs in ('EPSG:4326','EPSG:3435'):
            with self.assertRaises(ValueError):validate_frame(dict(FRAME,crs=crs))

    def test_job_column_migration_tolerates_a_column_added_by_another_worker(self):
        # Workers open the same journal at once: one may add a column between another's check and its ALTER.
        db=sqlite3.connect(':memory:',isolation_level=None)
        db.execute('CREATE TABLE jobs (tile TEXT, stage INTEGER)')
        _add_job_columns(db)
        columns={row[1] for row in db.execute('PRAGMA table_info(jobs)')}
        self.assertEqual({name for name,_ in JOB_COLUMNS},columns-{'tile','stage'})
        # Re-running on a migrated table, or on a table another worker has just migrated, is not an error.
        _add_job_columns(db)
        db2=sqlite3.connect(':memory:',isolation_level=None)
        db2.execute('CREATE TABLE jobs (tile TEXT, stage INTEGER, rebuild INTEGER NOT NULL DEFAULT 0)')
        _add_job_columns(db2)
        self.assertEqual(len(JOB_COLUMNS)+2,len({row[1] for row in db2.execute('PRAGMA table_info(jobs)')}))

    def test_journal_fences_expired_workers_and_resume_does_not_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);plan=fixture_plan();path=root/'jobs.sqlite'
            journal=Journal(path,plan)
            self.assertIsNone(journal.claim('geometry','worker',now=1))
            job=journal.claim('sources','old',now=1,lease_seconds=2)
            # A concurrent connection cannot claim the same tile while its lease lives.
            second=Journal(path,plan)
            other=second.claim('sources','other',now=2,lease_seconds=10)
            self.assertNotEqual(job['tile'],other['tile'])
            retry=second.claim('sources','new',now=4)
            self.assertEqual(job['tile'],retry['tile']);self.assertNotEqual(job['token'],retry['token'])
            receipt=root/'receipt.json'
            receipt.write_text(json.dumps({'tile':job['tile'],'stage':'sources','result':'pass'}))
            with self.assertRaises(ValueError):journal.finish(job,receipt,now=5)
            second.finish(retry,receipt,now=5)
            journal.close();second.close()
            journal=Journal(path,plan)
            self.assertEqual(sum(s['count'] for s in journal.summary()),64)
            next_job=journal.claim('geometry','worker',now=6)
            self.assertEqual(next_job['tile'],job['tile'])
            self.assertIsNone(journal.claim('appearance','worker',now=6))
            journal.close()
            changed=copy.deepcopy(plan);changed['frame']['west']=99
            with self.assertRaises(ValueError):Journal(path,changed)

    def test_changed_receipt_cannot_unlock_next_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);journal=Journal(root/'jobs.sqlite',fixture_plan())
            job=journal.claim('sources','worker',now=1)
            receipt=root/'receipt.json'
            receipt.write_text(json.dumps({'tile':job['tile'],'stage':'sources','result':'fail'}))
            with self.assertRaises(ValueError):journal.finish(job,receipt,now=2)
            receipt.write_text(json.dumps({'tile':job['tile'],'stage':'sources','result':'pass'}))
            journal.finish(job,receipt,now=2)
            receipt.write_text('{}')
            with self.assertRaises(ValueError):journal.claim('geometry','worker',now=3)
            journal.close()

    def test_failed_source_does_not_block_other_tiles_or_unlock_geometry(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);journal=Journal(root/'jobs.sqlite',fixture_plan())
            job=journal.claim('sources','worker',now=1)
            receipt=root/'failure.json';receipt.write_text(json.dumps(dict(job,result='failed',error='missing source')))
            journal.fail(job,receipt)
            self.assertIsNone(journal.claim('geometry','worker',now=2))
            other=journal.claim('sources','worker',now=2)
            self.assertNotEqual(other['tile'],job['tile'])
            with self.assertRaises(ValueError):journal.fail(job,receipt)
            journal.close()

    def test_source_locality_schedule_is_deterministic_after_frontier(self):
        with tempfile.TemporaryDirectory() as folder:
            plan=fixture_plan(); path=Path(folder)/'jobs.sqlite'
            # Force the first two tiles into two source groups and use a
            # threshold below their priorities so the locality branch is used.
            ordered=sorted(plan['tiles'],key=lambda tile:(tile['priority'],tile['id']))
            source_order={tile['id']:('b' if tile['id']==ordered[0]['id'] else
                                      'a' if tile['id']==ordered[1]['id'] else 'z')
                          for tile in ordered}
            journal=Journal(path,plan,source_order=source_order)
            first=journal.claim('sources','worker',now=1,source_locality_after=0)
            self.assertEqual(first['tile'],ordered[1]['id'])
            journal.close()

    def test_explicit_retry_requeues_only_failed_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); journal=Journal(root/'jobs.sqlite',fixture_plan())
            job=journal.claim('sources','worker',now=1)
            failure=root/'failure.json'; failure.write_text(json.dumps(dict(job,result='failed',error='transient')))
            journal.fail(job,failure)
            self.assertEqual(journal.requeue_failed(('sources',)),1)
            retry=journal.claim('sources','worker',now=2)
            self.assertEqual(retry['tile'],job['tile'])
            self.assertEqual(journal.requeue_failed(('sources',)),0)
            journal.close()

    def test_locked_owner_restart_requeues_its_abandoned_leases_only(self):
        with tempfile.TemporaryDirectory() as folder:
            journal=Journal(Path(folder)/'jobs.sqlite',fixture_plan())
            abandoned=journal.claim('sources','restarted-owner',now=1)
            other=journal.claim('sources','other-owner',now=1)
            self.assertEqual(journal.requeue_owner_leases('restarted-owner'),1)
            retry=journal.claim('sources','restarted-owner',now=2)
            self.assertEqual(retry['tile'],abandoned['tile'])
            state=journal.db.execute('SELECT state FROM jobs WHERE tile=? AND stage=0',(other['tile'],)).fetchone()[0]
            self.assertEqual(state,'running')
            journal.close()

    def test_deferred_job_cools_down_while_worker_steals_other_work(self):
        with tempfile.TemporaryDirectory() as folder:
            journal=Journal(Path(folder)/'jobs.sqlite',fixture_plan())
            delayed=journal.claim('sources','worker-a',now=1)
            journal.defer(delayed,5,'shared source still building',now=1)
            self.assertIsNone(journal.claim_exact('sources',delayed['tile'],'worker-b',now=5))
            other=journal.claim('sources','worker-b',now=2)
            self.assertNotEqual(other['tile'],delayed['tile'])
            retry=journal.claim_exact('sources',delayed['tile'],'worker-c',now=6)
            self.assertEqual(retry['tile'],delayed['tile'])
            row=journal.db.execute('SELECT deferrals,defer_reason FROM jobs WHERE tile=? AND stage=0',
                                   (delayed['tile'],)).fetchone()
            self.assertEqual((row['deferrals'],row['defer_reason']),(1,'shared source still building'))
            journal.close()

    def test_targeted_retry_leaves_other_failed_tiles_fenced(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); plan=fixture_plan(); journal=Journal(root/'jobs.sqlite',plan)
            failed=[]
            for sequence in range(2):
                job=journal.claim('sources','worker',now=sequence+1)
                failure=root/f'failure-{sequence}.json'
                failure.write_text(json.dumps(dict(job,result='failed',error='independent validation')))
                journal.fail(job,failure); failed.append(job['tile'])
            self.assertEqual(journal.requeue_failed(('sources',),tiles=(failed[0],)),1)
            states=dict(journal.db.execute('SELECT tile,state FROM jobs WHERE stage=0'))
            self.assertEqual(states[failed[0]],'pending')
            self.assertEqual(states[failed[1]],'failed')
            journal.close()

    def test_exact_claim_waits_for_prior_stages_and_leaves_other_jobs_pending(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); plan=fixture_plan(); journal=Journal(root/'jobs.sqlite',plan)
            tile=plan['tiles'][0]['id']; other=plan['tiles'][1]['id']
            self.assertIsNone(journal.claim_exact('appearance',tile,'roof',now=1))
            for stage in ('sources','geometry'):
                job=journal.claim_exact(stage,tile,'geometry',now=2)
                receipt=root/f'{stage}.json';receipt.write_text(json.dumps(dict(job,result='pass')))
                journal.finish(job,receipt,now=3)
            claimed=journal.claim_exact('appearance',tile,'roof',now=4)
            self.assertEqual(claimed['tile'],tile)
            self.assertEqual(journal.db.execute('SELECT state FROM jobs WHERE tile=? AND stage=2',(other,)).fetchone()[0],'pending')
            journal.close()

    def test_named_route_precedes_locality_but_keeps_running_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            plan=fixture_plan();path=Path(folder)/'jobs.sqlite';journal=Journal(path,plan)
            tiles=[tile['id'] for tile in sorted(plan['tiles'],key=lambda t:t['id'])]
            running=journal.claim('sources','worker',now=1)
            self.assertEqual(journal.prioritize_tiles([tiles[-1],tiles[-2]],'north-road'),4)
            next_job=journal.claim('sources','worker',now=2,source_locality_after=0)
            self.assertEqual(next_job['tile'],tiles[-1])
            row=journal.db.execute('SELECT state,route_rank FROM jobs WHERE tile=? AND stage=0',(running['tile'],)).fetchone()
            self.assertEqual((row['state'],row['route_rank']),('running',None))
            journal.close()


if __name__=='__main__':unittest.main()
