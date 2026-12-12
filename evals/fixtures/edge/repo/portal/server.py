"""The web app and its helpers."""
import os

DEBUG = os.environ.get("APP_DEBUG") == "1"


class App:
    def get(self, path):
        return lambda fn: fn


app = App()
metrics_registry = None


def require_user(fn):
    return fn


def require_admin(fn):
    return fn
