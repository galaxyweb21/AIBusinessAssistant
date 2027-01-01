"""Guards the views/ package split: no view may reference a name its module lacks."""
import builtins
import dis
import importlib
import inspect
import pkgutil
import types

from django.test import SimpleTestCase

PACKAGES = ["inventory.views", "sales.views"]


def _code_objects(code):
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _code_objects(const)


def _missing_globals(module):
    missing = {}
    for name, obj in vars(module).items():
        if getattr(obj, "__module__", None) != module.__name__:
            continue
        targets = []
        if inspect.isfunction(obj):
            targets.append(obj.__code__)
        elif inspect.isclass(obj):
            targets += [f.__code__ for f in vars(obj).values() if inspect.isfunction(f)]
        # login_required & co. wrap views with functools.wraps: skip wrapper code from other files
        targets = [c for c in targets if c.co_filename == getattr(module, "__file__", None)]
        for root in targets:
            for code in _code_objects(root):
                for ins in dis.get_instructions(code):
                    if ins.opname in ("LOAD_GLOBAL", "LOAD_NAME"):
                        n = ins.argval
                        if n not in vars(module) and not hasattr(builtins, n):
                            missing.setdefault(name, set()).add(n)
    return missing


class ViewModuleIntegrityTests(SimpleTestCase):
    def test_no_unresolved_globals_in_view_modules(self):
        problems = {}
        for pkg_name in PACKAGES:
            pkg = importlib.import_module(pkg_name)
            mods = [pkg] + [
                importlib.import_module(f"{pkg_name}.{m.name}")
                for m in pkgutil.iter_modules(getattr(pkg, "__path__", []))
            ]
            for mod in mods:
                for func, names in _missing_globals(mod).items():
                    problems[f"{mod.__name__}.{func}"] = sorted(names)
        self.assertEqual(problems, {})

    def test_url_modules_still_expose_every_view(self):
        from django.urls import get_resolver
        for pattern in get_resolver().reverse_dict.values():
            pass  # reverse_dict build already imports every view callable
        import inventory.views as iv, sales.views as sv
        for name in ("inventory", "update_inventory", "create_purchase", "warehouse_list", "expiry_dashboard"):
            self.assertTrue(callable(getattr(iv, name)), name)
        for name in ("sales", "refund_sale", "tax_list", "customers", "InsufficientStockError"):
            self.assertTrue(hasattr(sv, name), name)
