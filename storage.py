"""Static files storage: compressed + content-hashed names.

Hashed file names (``app.3f2a9c1d.css``) let browsers and CDNs cache static
assets forever, and every deploy busts the cache automatically, so the manual
``?v=1`` cache-busters are no longer needed.

Forgiving on purpose: if a template references a file that is not in the
manifest (e.g. in tests before ``collectstatic`` has run) the plain URL is used
instead of raising an error and taking the page down.
"""
from whitenoise.storage import CompressedManifestStaticFilesStorage


class ForgivingManifestStaticFilesStorage(CompressedManifestStaticFilesStorage):
    manifest_strict = False

    # Vendor bundles point at ``*.map`` source maps we do not ship; ignore those
    # references instead of failing ``collectstatic``.
    patterns = tuple(
        (ext, tuple(rule for rule in rules if "sourceMappingURL" not in rule[0]))
        for ext, rules in CompressedManifestStaticFilesStorage.patterns
    )

    def stored_name(self, name):
        try:
            return super().stored_name(name)
        except ValueError:
            return name
