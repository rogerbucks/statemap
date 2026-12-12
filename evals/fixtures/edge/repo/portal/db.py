"""A stand-in data store."""


class Db:
    def query(self, table, **where):
        return []


db = Db()
