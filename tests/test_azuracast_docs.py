"""Execute the published AzuraCast transition, including version selection."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import wave

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "azuracast.md"


@unittest.skipUnless(shutil.which("liquidsoap"), "Liquidsoap is not installed")
class AzuraCastDocumentationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        text = DOC.read_text().split("<!-- azuracast-crossfade-example -->", 1)[1]
        self.example = re.search(r"```liquidsoap\n(.*?)\n```", text, re.S)[1]
        self.readme = (REPO / "README.md").read_text().split("## Applying the crossfade", 1)[1]
        self.readme = self.readme.split("## Optional minimum fade-out", 1)[0]

    def run_script(self, name, code):
        path = self.root / (name + ".liq")
        path.write_text(code)
        p = subprocess.run(["liquidsoap", str(path)], capture_output=True,
                           text=True, timeout=20)
        self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-5000:])
        return p.stdout + p.stderr

    def check_script(self, path):
        p = subprocess.run(["liquidsoap", "--check", str(path)], cwd=self.root,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-5000:])

    def test_readme_transitions(self):
        transitions = re.findall(r"```liquidsoap\n(def cue_file_transition.*?)\n```",
                                 self.readme, re.S)
        self.assertEqual(len(transitions), 2)
        for transition in transitions:
            with self.subTest(transition=transition):
                path = self.root / "readme.liq"
                path.write_text(f'%include {json.dumps(str(REPO / "autocue.cue_file.liq"))}\n'
                                'radio = blank()\n' + transition + '\noutput.dummy(radio)\n')
                self.check_script(path)

    def test_local_playback_example(self):
        self.check_script(REPO / "test_autocue.cue_file.liq")

    def render(self, name, *, reference, live, explicit):
        # Compare the documented add with the standard linear transition on
        # 2.5 and with the original metadata-driven fades on 2.4.
        transition = '''def live_aware_crossfade(old,new) =
  if azuracast.to_live() then
    sequence([fade.out(duration=2.5,old.source),fade.in(duration=0.1,new.source)])
  else
%ifversion >= 2.5.0
    cross.simple(
      fade_in=0.1, fade_out=2.5,
      initial_fade_in_metadata=[("liq_fade_in_type","lin"), ...new.metadata],
      initial_fade_out_metadata=[("liq_fade_out_type","lin"), ...old.metadata],
      old.source, new.source
    )
%else
    add(normalize=false,[
      fade.in(type="lin",initial_metadata=new.metadata,duration=0.1,new.source),
      fade.out(type="lin",initial_metadata=old.metadata,duration=2.5,old.source)])
%endif
  end
end
radio=cross(duration=2.5,live_aware_crossfade,radio)
''' if reference else self.example
        wav = self.root / (name + ".wav")
        code = f'''
settings.frame.duration := 0.02
%include {json.dumps(str(REPO / "autocue.cue_file.liq"))}
let azuracast = {{to_live=fun()->{str(live).lower()}}}
def track(freq, start, incoming) =
  m=autocue.metadata(implementation="test",{{cue_in=0.,cue_out=4.,fade_in=0.7,fade_out=2.,start_next=start}})
  metadata.map(insert_missing=true,update=false,fun(_)->[...incoming,...m],
    sine(duration=4.,amplitude=0.1,freq))
end
radio=sequence([
  track(440.,3.2,[]),
  track(880.,3.2,{ '[("liq_fade_in_delay","0.4")]' if explicit else '[]'}),
  track(660.,4.,[])])
''' + transition + f'''
clock.assign_new(sync="none",[radio])
output.file(%wav,fallible=true,{json.dumps(str(wav))},radio)
thread.run(delay=2.,fun()->shutdown())
'''
        self.run_script(name, code)
        with wave.open(str(wav)) as f:
            pcm = f.readframes(f.getnframes())
        self.assertGreater(len(pcm), 100000)
        self.assertTrue(any(pcm))
        return hashlib.sha256(pcm).hexdigest()

    def test_documented_add_matches_reference_for_delayed_entry(self):
        self.assertEqual(self.render("doc", reference=False, live=False, explicit=False),
                         self.render("reference", reference=True, live=False, explicit=False))

    def test_documented_add_preserves_explicit_incoming_delay(self):
        self.assertEqual(self.render("doc", reference=False, live=False, explicit=True),
                         self.render("reference", reference=True, live=False, explicit=True))

    def test_documented_live_branch_remains_sequential(self):
        self.assertEqual(self.render("doc", reference=False, live=True, explicit=False),
                         self.render("reference", reference=True, live=True, explicit=False))
