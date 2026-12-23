"""Find the scripts and examples in a checkout, an editable install or a wheel."""
import importlib.util
import os

PACKAGE = os.path.dirname(os.path.abspath(__file__))


def _locate(checkout_name, wheel_name, marker):
    for path in (os.path.join(PACKAGE, wheel_name),
                 os.path.join(os.path.dirname(PACKAGE), checkout_name)):
        if os.path.isfile(os.path.join(path, marker)):
            return path
    raise RuntimeError("jobpipe is installed without its %s directory" % checkout_name)


def scripts_dir():
    return _locate("scripts", "_scripts", "queue.py")


def example_config():
    return os.path.join(_locate("examples", "_examples", "config.yaml"), "config.yaml")


def markets_dir():
    return _locate("markets", "_markets", "generic.yaml")


def script_module(name):
    """Import one self-contained script by path.

    scripts/ itself stays off ``sys.path``: its queue.py would shadow the standard
    library. This only works for a script that imports no other script.
    """
    spec = importlib.util.spec_from_file_location(
        "jobpipe_script_" + name, os.path.join(scripts_dir(), name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
