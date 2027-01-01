import io
import tarfile
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from accounts.voice import offline_engine

FILES = {
    "vosk-model-small-en-us-0.15/am/final.mdl": b"mdl",
    "vosk-model-small-en-us-0.15/conf/mfcc.conf": b"--use-energy=false",
    "vosk-model-small-en-us-0.15/conf/model.conf": b"--min-active=200",
    "vosk-model-small-en-us-0.15/graph/words.txt": b"hello 1",
    "vosk-model-small-en-us-0.15/graph/HCLr.fst": b"fst",
    "vosk-model-small-en-us-0.15/ivector/final.ie": b"ie",
}


def make_zip(path, files=FILES):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)


class InstallOfflineSpeechTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.settings = override_settings(BASE_DIR=self.base)
        self.settings.enable()
        self.addCleanup(self.settings.disable)
        self.target = self.base / "static" / "vosk" / "model.tar.gz"

    def test_installs_a_downloaded_zip_in_the_format_the_browser_engine_loads(self):
        src = self.base / "model.zip"
        make_zip(src)
        call_command("install_offline_speech", str(src), stdout=io.StringIO())
        with tarfile.open(self.target) as tf:
            names = set(tf.getnames())
        self.assertIn("model/am/final.mdl", names)
        self.assertIn("model/graph/words.txt", names)
        self.assertIn("model/conf/mfcc.conf", names)

    def test_rejects_archives_that_are_not_a_speech_model(self):
        src = self.base / "other.zip"
        make_zip(src, {"readme.txt": b"hi"})
        with self.assertRaises(CommandError):
            call_command("install_offline_speech", str(src), stdout=io.StringIO())
        self.assertFalse(self.target.exists())

    def test_rejects_incomplete_models(self):
        src = self.base / "partial.zip"
        make_zip(src, {"m/am/final.mdl": b"x"})
        with self.assertRaises(CommandError):
            call_command("install_offline_speech", str(src), stdout=io.StringIO())

    def test_rejects_path_traversal(self):
        src = self.base / "evil.zip"
        with zipfile.ZipFile(src, "w") as zf:
            zf.writestr("../../evil.txt", b"x")
            zf.writestr("m/am/final.mdl", b"x")
        with self.assertRaises(CommandError):
            call_command("install_offline_speech", str(src), stdout=io.StringIO())
        self.assertFalse((self.base.parent / "evil.txt").exists())

    def test_accepts_a_tar_gz_and_a_folder(self):
        folder = self.base / "unpacked"
        for name, data in FILES.items():
            f = folder / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
        call_command("install_offline_speech", str(folder), stdout=io.StringIO())
        self.assertTrue(self.target.exists())
        self.target.unlink()
        tgz = self.base / "m.tar.gz"
        with tarfile.open(tgz, "w:gz") as tf:
            tf.add(folder, arcname="whatever")
        call_command("install_offline_speech", str(tgz), stdout=io.StringIO())
        self.assertTrue(self.target.exists())

    def test_check_reports_status(self):
        out = io.StringIO()
        call_command("install_offline_speech", "--check", stdout=out)
        self.assertIn("No offline speech model", out.getvalue())


class OfflineEngineAvailabilityTests(TestCase):
    def test_no_offline_config_until_a_model_is_installed(self):
        with mock.patch("django.contrib.staticfiles.finders.find", return_value=None), \
                mock.patch("django.contrib.staticfiles.storage.staticfiles_storage.exists", return_value=False):
            self.assertEqual(offline_engine(), {})

    def test_config_has_engine_worker_and_model_urls_once_installed(self):
        with mock.patch("django.contrib.staticfiles.finders.find", return_value="/x/model.tar.gz"):
            cfg = offline_engine()
        self.assertTrue(cfg["engine"].endswith(".js") and "vosk-worker" in cfg["worker"] and "model" in cfg["model"])

    def test_worker_file_gets_its_own_csp_and_the_page_policy_stays_strict(self):
        from django.conf import settings
        headers = {}
        settings.WHITENOISE_ADD_HEADERS_FUNCTION(headers, "/x/vosk-worker.js", "/static/vendor/vosk/vosk-worker.js")
        self.assertIn("'unsafe-eval'", headers["Content-Security-Policy"])
        other = {}
        settings.WHITENOISE_ADD_HEADERS_FUNCTION(other, "/x/a.js", "/static/js/voice-nav.js")
        self.assertEqual(other, {})
        from AIBusinessAssistant.csp import build_policy
        self.assertNotIn("unsafe-eval", build_policy("n"))
