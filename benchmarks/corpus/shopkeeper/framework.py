"""Tiny stand-ins for Flask, Celery and click, so the corpus needs nothing installed."""


class App:
    """Registers web routes (like Flask) and background tasks (like Celery)."""

    def __init__(self, name):
        self.name = name
        self.routes = {}
        self.tasks = {}

    def route(self, path, methods=("GET",)):
        def register(func):
            for method in methods:
                self.routes[(method, path)] = func
            return func

        return register

    def task(self, func):
        self.tasks[func.__name__] = func
        return func

    def dispatch(self, method, path, **params):
        return self.routes[(method, path)](**params)

    def run_task(self, name, *args):
        print(f"[{self.name}] running {name}")
        return self.tasks[name](*args)


class _Click:
    """Just enough of click: commands register themselves by name."""

    def __init__(self):
        self.commands = {}

    def command(self, name=None):
        def register(func):
            self.commands[name or func.__name__] = func
            return func

        return register

    def invoke(self, argv):
        name, *args = argv
        return self.commands[name](*args)


click = _Click()
