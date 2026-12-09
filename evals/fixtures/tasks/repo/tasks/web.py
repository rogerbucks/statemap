"""Stand-ins for the web framework: a route decorator and a signed-in user check."""


def route(path):
    def deco(fn):
        fn.route = path
        return fn
    return deco


def require_user(request):
    if not request.user:
        raise PermissionError("sign in first")
    return request.user
