"""Install the offline speech model used by voice control when there is no internet.

Download a Vosk model once (for example ``vosk-model-small-en-us-0.15.zip``, about 40 MB, from
https://alphacephei.com/vosk/models) and run::

    python manage.py install_offline_speech path/to/vosk-model-small-en-us-0.15.zip
    python manage.py collectstatic --noinput        # production only

The archive is checked, repackaged as ``static/vosk/model.tar.gz`` (the format the in-browser engine
loads) and nothing is executed from it. Accepts a .zip, a .tar.gz/.tgz, or an unpacked model folder.
"""
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

MAX_BYTES = 600 * 1024 * 1024          # refuse absurd archives
REQUIRED = ("am/final.mdl", "conf/mfcc.conf")


def _graph_ok(root: Path) -> bool:
    return (root / "graph" / "words.txt").is_file() or (root / "graph" / "HCLG.fst").is_file() or (root / "graph" / "HCLr.fst").is_file()


def find_model_root(base: Path):
    """The folder that directly contains am/final.mdl (the model itself)."""
    if (base / "am" / "final.mdl").is_file():
        return base
    for hit in sorted(base.rglob("final.mdl")):
        if hit.parent.name == "am":
            return hit.parent.parent
    return None


def safe_extract_zip(src: Path, dest: Path):
    with zipfile.ZipFile(src) as zf:
        total = 0
        for info in zf.infolist():
            name = PurePosixPath(info.filename)
            if name.is_absolute() or ".." in name.parts:
                raise CommandError(f"Unsafe path in archive: {info.filename}")
            total += info.file_size
            if total > MAX_BYTES:
                raise CommandError("Archive is unreasonably large; is this really a speech model?")
        zf.extractall(dest)  # nosec B202 - every entry was validated above


def safe_extract_tar(src: Path, dest: Path):
    with tarfile.open(src, "r:*") as tf:
        total = 0
        for m in tf.getmembers():
            name = PurePosixPath(m.name)
            if name.is_absolute() or ".." in name.parts or m.issym() or m.islnk() or m.isdev():
                raise CommandError(f"Unsafe entry in archive: {m.name}")
            total += m.size
            if total > MAX_BYTES:
                raise CommandError("Archive is unreasonably large; is this really a speech model?")
        tf.extractall(dest)  # noqa: S202  # nosec B202 - every entry was validated above (no absolute paths, '..', links or devices)


def build_model_archive(model_root: Path, target: Path):
    """Write the in-browser engine's format: tar.gz with a single top-level folder called ``model``."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    with tarfile.open(tmp, "w:gz") as tf:
        tf.add(model_root, arcname="model", filter=lambda ti: ti if (ti.isfile() or ti.isdir()) else None)
    tmp.replace(target)


class Command(BaseCommand):
    help = "Install an offline speech model (Vosk) so voice control works without internet."

    def add_arguments(self, parser):
        parser.add_argument("source", nargs="?", help="Downloaded model: .zip, .tar.gz or an unpacked folder")
        parser.add_argument("--check", action="store_true", help="Only report whether a model is installed")

    def handle(self, *args, **opts):
        target = Path(settings.BASE_DIR) / "static" / "vosk" / "model.tar.gz"
        if opts["check"] or not opts["source"]:
            if target.is_file():
                self.stdout.write(self.style.SUCCESS(f"Offline speech model installed ({target.stat().st_size // (1024 * 1024)} MB): {target}"))
            else:
                self.stdout.write("No offline speech model installed. Run: python manage.py install_offline_speech <downloaded model.zip>")
            return
        source = Path(opts["source"]).expanduser()
        if not source.exists():
            raise CommandError(f"Not found: {source}")
        with tempfile.TemporaryDirectory(prefix="vosk-install-") as tmp:
            work = Path(tmp)
            if source.is_dir():
                base = source
            else:
                base = work / "x"
                base.mkdir()
                try:
                    if zipfile.is_zipfile(source):
                        safe_extract_zip(source, base)
                    elif tarfile.is_tarfile(source):
                        safe_extract_tar(source, base)
                    else:
                        raise CommandError("Unsupported file: give a .zip, .tar.gz or a model folder.")
                except (zipfile.BadZipFile, tarfile.TarError, EOFError, OSError) as exc:
                    raise CommandError(f"Could not read the archive: {exc}") from exc
            root = find_model_root(base)
            if root is None:
                raise CommandError("This does not look like a Vosk model (no am/final.mdl found).")
            missing = [r for r in REQUIRED if not (root / r).is_file()]
            if missing or not _graph_ok(root):
                raise CommandError("Incomplete model; missing: " + ", ".join(missing + ([] if _graph_ok(root) else ["graph/*"])))
            build_model_archive(root, target)
        size = target.stat().st_size // (1024 * 1024)
        self.stdout.write(self.style.SUCCESS(f"Installed offline speech model ({size} MB) -> {target}"))
        self.stdout.write("Production: run `python manage.py collectstatic --noinput`, then reload the app. Voice control will say \"offline speech ready\" when it first loads it.")
