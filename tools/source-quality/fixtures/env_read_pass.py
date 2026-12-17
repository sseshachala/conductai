import os


def lazy():
    return os.environ.get("SOME_TIMEOUT")


class Holder:
    def method(self):
        return os.getenv("SOME_MODE")
