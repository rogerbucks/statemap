"""A tiny task board: add a task, finish it, reopen it, restore it from the archive."""

from enum import Enum

from .web import require_user, route


class Status(Enum):
    NEW = "new"
    OPEN = "open"
    DONE = "done"
    ARCHIVED = "archived"  # planned: nothing moves a task here yet


class Task:
    def __init__(self, title, owner):
        self.title = title
        self.owner = owner
        self.status = Status.NEW


TASKS = {}


@route("POST /tasks")
def create(request):
    user = require_user(request)
    task = Task(request.json["title"], user)
    task.status = Status.OPEN
    TASKS[id(task)] = task
    return task


@route("POST /tasks/<tid>/done")
def complete(request, tid):
    require_user(request)
    task = TASKS[tid]
    if task.status is Status.OPEN:
        task.status = Status.DONE
    return task


@route("POST /tasks/<tid>/reopen")
def reopen(request, tid):
    require_user(request)
    task = TASKS[tid]
    if task.status is Status.DONE:
        task.status = Status.OPEN
    return task


@route("POST /tasks/<tid>/restore")
def restore(request, tid):
    require_user(request)
    task = TASKS[tid]
    if task.status is Status.ARCHIVED:
        task.status = Status.DONE
    return task
