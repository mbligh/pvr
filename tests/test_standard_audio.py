"""Exercise actual AAC conversion and preservation of encoded video/audio."""
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

from downloaders.staged import standard_audio
from inventory.scan import probe_video


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "requires ffmpeg and ffprobe")
class StandardAudioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = pathlib.Path(tmp.name)
        self.source = self.stage / "input.mkv"

    def ffmpeg(self, *args):
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
                        *args], check=True, capture_output=True)

    def packets(self, path, stream):
        result = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", stream, "-show_packets",
            "-show_data_hash", "sha256", "-show_entries", "packet=data_hash",
            "-of", "json", str(path)])
        return [row["data_hash"] for row in json.loads(result)["packets"]]

    def test_surround_to_aac_stereo_preserves_video_and_compatible_second_track(self):
        self.ffmpeg("-f", "lavfi", "-i", "color=size=64x64:rate=25:duration=1",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=5.1",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a",
                    "-c:v", "mpeg4", "-c:a:0", "eac3", "-c:a:1", "aac",
                    "-ac:a:1", "2", "-t", "1", "-disposition:a:0", "0",
                    "-disposition:a:1", "default", str(self.source))
        original = probe_video(self.source)
        self.assertEqual(original["audio_streams"][0]["codec"], "eac3")
        target, media = standard_audio(self.source, self.stage)
        self.assertNotEqual(target, self.source)
        self.assertEqual(media["audio_codecs"], ["aac"])
        self.assertEqual(media["audio_tracks"], 2)
        self.assertTrue(all(track["channels"] == 2 for track in media["audio_streams"]))
        self.assertTrue(media["audio_streams"][1]["default"])
        self.assertEqual(self.packets(self.source, "v:0"), self.packets(target, "v:0"))
        self.assertEqual(self.packets(self.source, "a:1"), self.packets(target, "a:1"))
        self.assertEqual(standard_audio(target, self.stage)[0], target)

    def test_missing_default_flag_fixed_without_reencoding(self):
        self.ffmpeg("-f", "lavfi", "-i", "color=size=64x64:rate=25:duration=1",
                    "-f", "lavfi", "-i", "sine=sample_rate=48000",
                    "-c:v", "mpeg4", "-c:a", "aac", "-ac", "2",
                    "-t", "1", "-disposition:a:0", "0",
                    "-default_mode", "passthrough", str(self.source))
        original = probe_video(self.source)
        self.assertFalse(original["audio_streams"][0]["default"])
        target, media = standard_audio(self.source, self.stage)
        self.assertTrue(media["audio_streams"][0]["default"])
        self.assertEqual(self.packets(self.source, "a:0"), self.packets(target, "a:0"))

    def test_conversion_failure_never_overwrites_input(self):
        self.ffmpeg("-f", "lavfi", "-i", "color=size=64x64:rate=25:duration=1",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=5.1",
                    "-c:v", "mpeg4", "-c:a", "eac3", "-t", "1", str(self.source))
        before = self.source.read_bytes()
        with self.assertRaises(RuntimeError):
            standard_audio(self.source, self.stage, ffmpeg="false")
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse((self.stage / "standard-audio.mkv").exists())
