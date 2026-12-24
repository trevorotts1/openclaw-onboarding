import json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import stage_pre_release as intake
from guide_pipeline import captions
HERE=Path(__file__).resolve().parent

class CaptionPreflight(unittest.TestCase):
 def setUp(self):
  self.clip={'id':'example','script':'Hello there. Welcome back.'}
  self.pending={'durationMs':4000,'cues':[{'startMs':0,'endMs':1000,'text':'Hello there.'},{'startMs':1100,'endMs':2000,'text':'Welcome back.'}]}
  self.valid=captions(self.clip,self.pending['cues'],self.pending['durationMs']).encode()
 def check_bad(self,raw,diagnostic):
  with self.assertRaises(ValueError) as e:intake.validate_caption_draft(raw,self.clip,self.pending)
  self.assertIn('example:',str(e.exception));self.assertIn(diagnostic,str(e.exception))
 def test_valid_and_crlf(self):
  intake.validate_caption_draft(self.valid,self.clip,self.pending)
  intake.validate_caption_draft(self.valid.replace(b'\n',b'\r\n'),self.clip,self.pending)
 def test_partial_cue_at_boundary(self):self.check_bad(self.valid.split(b'\n\n00:00:01.100')[0]+b'\n','incomplete or extra')
 def test_partial_final_word(self):self.check_bad(self.valid.replace(b'Welcome back.',b'Welcome ba'),'text differs')
 def test_partial_timestamp(self):self.check_bad(self.valid.replace(b'00:00:01.100 --> 00:00:02.000',b'00:00:01.100 --> 00:00:02.'),'invalid or truncated timestamp')
 def test_overlap(self):self.check_bad(self.valid.replace(b'00:00:01.100',b'00:00:00.900'),'overlaps the previous cue')
 def test_zero_length(self):self.check_bad(self.valid.replace(b'00:00:02.000',b'00:00:01.100'),'must end after it starts')
 def test_end_beyond_media(self):self.check_bad(self.valid.replace(b'00:00:02.000',b'00:00:04.100'),'extends beyond the video')
 def test_invalid_clock_seconds(self):self.check_bad(self.valid.replace(b'00:00:02.000',b'00:00:60.000'),'invalid timestamp')
 def test_changed_but_in_bounds_timing(self):self.check_bad(self.valid.replace(b'00:00:01.100',b'00:00:01.200'),'timing differs')
 def test_bad_utf8(self):self.check_bad(self.valid+b'\xff','not valid UTF-8')
 def test_empty_cue_text(self):self.check_bad(self.valid.replace(b'Welcome back.',b' '),'missing or unsupported text')
 def test_extra_cue(self):self.check_bad(self.valid+b'\n00:00:02.100 --> 00:00:02.200\nExtra\n','incomplete or extra')
 def test_unsupported_markup(self):self.check_bad(self.valid.replace(b'Hello there.',b'<b>Hello</b> there.'),'missing or unsupported text')
 def test_invalid_pending_timings(self):
  bad={**self.pending,'cues':[{'startMs':0,'endMs':1000,'text':'Hello there.'},{'startMs':900,'endMs':2000,'text':'Welcome back.'}]}
  with self.assertRaisesRegex(ValueError,'invalid pending caption cue list'):intake.validate_caption_draft(self.valid,self.clip,bad)
 def test_copied_bytes_revalidated(self):
  with tempfile.TemporaryDirectory() as tmp:
   source=Path(tmp)/'source.vtt';target=Path(tmp)/'target.vtt';source.write_bytes(self.valid)
   def copy_truncated(_source, target_path): Path(target_path).write_bytes(self.valid.split(b'\n\n00:00:01.100')[0]+b'\n')
   with patch.object(intake.shutil,'copyfile',side_effect=copy_truncated):
    with self.assertRaisesRegex(ValueError,'incomplete or extra'):intake.copy_validated_caption(source,target,self.clip,self.pending)
 def test_stage_rejects_before_staging(self):
  with tempfile.TemporaryDirectory() as tmp:
   base=Path(tmp);media=base/'media';(media/'caption-drafts').mkdir(parents=True);(media/'ghl').mkdir();tmpdir=base/'temp';tmpdir.mkdir();account=base/'account.json';account.write_text(json.dumps({'locationName':'Synthetic','locationId':'lab'}));(media/'ghl/protected.json').write_text(json.dumps({'locationId':'lab','mode':'protected','inventoryMatched':1,'pending':False,'files':{'example.mp4':{}}}));(media/'caption-drafts/review.json').write_text(json.dumps({'state':'pending','authorizationRef':'','clips':{'example':self.pending}}));(media/'caption-drafts/example.vtt').write_bytes(self.valid.split(b'\n\n00:00:01.100')[0]+b'\n')
   output=base/'new-output'
   with patch.object(intake,'scripts',return_value={'example':self.clip}),patch.object(intake,'expected_account',return_value={'locationName':'Synthetic','locationId':'lab'}),patch.dict(os.environ,{'ATS_GUIDE_EXPECTED_ACCOUNT_FILE':str(base/'independent-pin')}):
    with self.assertRaisesRegex(ValueError,'incomplete or extra'):intake.stage(media,account,output,tmpdir)
   self.assertFalse(output.exists());self.assertEqual(list(tmpdir.iterdir()),[])
if __name__=='__main__':unittest.main(verbosity=2)
