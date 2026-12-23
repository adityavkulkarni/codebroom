"""Plugins are modules in this package that define any of HOOK_NAMES."""
import importlib

ENABLED = ["loyalty"]
HOOK_NAMES = ("before_checkout", "after_checkout")


def load():
    hooks = {name: [] for name in HOOK_NAMES}
    modules = [importlib.import_module(f"{__name__}.{plugin}") for plugin in ENABLED]
    for module in sorted(modules, key=lambda m: getattr(m, "PRIORITY", 100)):
        if setup := getattr(module, "configure", None):
            setup(hooks)
        for name in HOOK_NAMES:
            if hook := getattr(module, name, None):
                hooks[name].append(hook)
    return hooks
