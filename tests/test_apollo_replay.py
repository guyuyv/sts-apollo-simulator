import copy
import gzip
import json
import os
import sys
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

from tools.oracle_replay import read_recording
from tools.apollo_replay import read_clip, write_clip

ROOT = Path(__file__).resolve().parents[1]
TRACE = ROOT / 'tests/fixtures/a20-diagnostic/silent-1c-brew-free-second.jsonl.gz'
HEADER = dict(seq=0, type='header', format='apollo-replay', version=1, origin='diagnostic', start='segment', character='THE_SILENT', ascension=20, clock='recorder', fields=['hand','selected','potions','actions'])
FRAME = dict(seq=1, type='frame', step=8, branch='main', screen='HAND_SELECT', act=1, floor=1, turn=1, hand=[[0,'Defend_G']], selected=[], potions=[], actions=[['pick','hand',0]])
DEC = dict(seq=2, type='decision', before=1, step=9, branch='main', source='unknown', action=['pick','hand',0])
ROWS = [HEADER, FRAME, DEC, dict(FRAME, seq=3, step=9, hand=[], selected=FRAME['hand'], actions=[['confirm']]), dict(seq=4,type='end',reason='segment_end')]

class ClipTest(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            for ext in ('.jsonl','.jsonl.gz'):
                p = Path(d)/('sample'+ext)
                write_clip(p, ROWS)
                self.assertEqual(read_clip(p), (ROWS,'clip'))
                with self.assertRaises(FileExistsError): write_clip(p, ROWS)
                p.unlink(); write_clip(p, ROWS[:-1]); self.assertEqual(read_clip(p)[1], 'prefix')

    def test_invalid_records(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'x'
            for index, fields in [(0,dict(version=2)),(1,dict(seq=5)),(2,dict(before=0)),(2,dict(type='effect')),(2,dict(action=['pick','hand',3])),(1,dict(uuid='secret'))]:
                rows = copy.deepcopy(ROWS); rows[index].update(fields)
                p.write_text('\n'.join(map(json.dumps,rows)))
                with self.assertRaisesRegex(ValueError, f'line {index+1}:'): read_clip(p)
            p.write_text(json.dumps(HEADER)+'\n{')
            with self.assertRaisesRegex(ValueError,'line 2:'): read_clip(p)
            p = p.with_suffix('.gz')
            with gzip.open(p,'wb') as f: f.write(b' '*1048577)
            with self.assertRaisesRegex(ValueError,'line 1:'): read_clip(p)
            with gzip.open(p,'wt') as f: f.write('\n'.join(map(json.dumps,ROWS)))
            with patch('tools.apollo_replay.TOTAL', len(json.dumps(HEADER))+1):
                with self.assertRaisesRegex(ValueError,'line 2:.*size limit'): read_clip(p)

@unittest.skipUnless(TRACE.is_file(), 'requires local replay archive')
class LegacyTest(unittest.TestCase):
    def setUp(self):
        with gzip.open(TRACE,'rt') as f: self.header,self.rows=read_recording(f,12)

    def clip(self):
        from tools.apollo_legacy import selection_clip
        return selection_clip(self.header,self.rows)

    def test_fixture(self):
        clip=self.clip(); frames=clip[1:-1:2]
        self.assertEqual([r['action'] for r in clip[2:-1:2]], [['pick','hand',0],['use','potions',1],['use','potions',0],['confirm']])
        self.assertEqual(read_clip(ROOT/'tests/fixtures/apollo-replay/silent-1c-selection.jsonl'),(clip,'clip'))
        self.assertEqual([f['step'] for f in frames],list(range(8,13)))
        self.assertEqual([f['selected'] for f in frames],[[],*([[[0,'Defend_G']]]*3),[]])
        self.assertEqual(frames[0]['hand'][3],[3,'Defend_G'])
        self.assertEqual([p[0] for p in frames[-1]['potions']],['Regen Potion','SteroidPotion'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'clip.gz'; write_clip(p,clip); self.assertEqual(read_clip(p),(clip,'clip'))
        text=json.dumps(self.rows)
        for c in self.rows[7]['original']['game_state']['screen_state']['hand']:
            text=text.replace(c['uuid'],'renamed-'+c['uuid'])
        self.rows=json.loads(text); self.rows[8]['original']['recorder']={'rng':'changed'}
        self.assertEqual(self.clip(),clip)

    @unittest.skipUnless(os.environ.get('TOOLKIT'), 'set TOOLKIT for native replay')
    def test_native_selection_references(self):
        from tools.oracle_replay import read_env_mask
        from tools.oracle_smoke import simulator_header
        frames = {r['step']: r for r in self.clip() if r['type'] == 'frame' and r['screen'] == 'HAND_SELECT'}
        with patch.object(sys, 'path', [os.environ['TOOLKIT'], *sys.path]), patch.dict(os.environ, STS_REPLAY_EXE=str(ROOT/'build/sts_replay')):
            from tools.oracle_adapter import A20Adapter
            sim = A20Adapter(sections=('run','combat'))
            try:
                sim.reset(simulator_header(self.header))
                for r in self.rows:
                    sim.step(r['command'])
                    frame = frames.get(r['step'])
                    if frame is None: continue
                    picks = sim.hand_sel
                    hand = sim.st['battle']['hand']
                    mask = read_env_mask(sim.proc, picks)
                    self.assertEqual([[i,hand[i]['id']] for i in picks],frame['selected'])
                    self.assertEqual([[i,c['id']] for i,c in enumerate(hand) if i not in picks],frame['hand'])
                    actions = [['pick','hand',i] for i in range(64) if mask[81+i] and i not in picks]
                    if mask[145]: actions.append(['confirm'])
                    actions.extend(['use','potions',i] for i in range(5) if mask[50+5*i])
                    self.assertCountEqual(actions,frame['actions'])
            finally:
                proc = sim.proc
                sim.close()
                if proc is not None: proc.stdout.close()

    def test_reject_bad_inputs(self):
        original=self.rows
        for mutation in ('missing','duplicate','swap','slot','unknown'):
            self.rows=copy.deepcopy(original)
            first=self.rows[7]['original']['game_state']['screen_state']['hand']
            if mutation=='missing': del first[0]['uuid']
            elif mutation=='duplicate': first[1]['uuid']=first[0]['uuid']
            elif mutation=='swap':
                s=self.rows[8]['original']['game_state']['screen_state']; s['selected'][0],s['hand'][2]=s['hand'][2],s['selected'][0]
            else: self.rows[9]['command']='potion use 8' if mutation=='slot' else 'wait'
            with self.assertRaises(ValueError,msg=mutation): self.clip()
