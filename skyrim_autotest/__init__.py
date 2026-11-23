"""Load this package's filesystem modules directly from their source."""
from hashlib import sha256
from importlib.machinery import PathFinder, SourceFileLoader, SourcelessFileLoader
from os.path import abspath, dirname, normcase, sep
import sys


__version__ = "0.4.0.dev0"
_source_root = normcase(dirname(abspath(__file__)))
_compiled_sources = {}


class _SourceLoader(SourceFileLoader):
    def get_code(self, fullname):
        raw = self.get_data(self.path)
        code = self.source_to_code(raw, self.path)
        _compiled_sources.setdefault(self.path, set()).add(sha256(raw).hexdigest())
        return code


class _SourceFinder:
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(__name__ + '.'):
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is None or not spec.origin:
            return None
        origin = normcase(abspath(spec.origin))
        if not origin.startswith(_source_root + sep):
            return None
        if isinstance(spec.loader, SourcelessFileLoader):
            raise ImportError('Skyrim Autotest requires source for ' + fullname)
        if isinstance(spec.loader, SourceFileLoader):
            spec.loader = _SourceLoader(fullname, spec.origin)
            return spec
        return None


sys.meta_path.insert(0, _SourceFinder())
