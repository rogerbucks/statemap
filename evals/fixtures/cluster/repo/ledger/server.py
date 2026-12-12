"""The ledger service: its app object, helpers and settings."""
import os

DEBUG = os.environ.get("LEDGER_DEBUG") == "true"


class App:
    def get(self, path):
        return lambda fn: fn


app = App()
metrics_registry = None


def require_user(fn):
    return fn


def require_admin(fn):
    return fn
