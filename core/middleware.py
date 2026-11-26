"""Don't let the browser cache signed-in pages.

Fixes two back-button problems: (1) after signing in, pressing Back showed the login form again although the
user was signed in; (2) after signing out, Back showed the cached dashboard. Pages for signed-in users and the
login page are sent with Cache-Control: no-store, so Back always asks the server, which redirects correctly.
"""
from django.utils.cache import add_never_cache_headers


class NoStoreForAuthenticated:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        ctype = response.get("Content-Type", "")
        if ctype.startswith("text/html") and (request.user.is_authenticated or request.path.startswith("/accounts/")):
            add_never_cache_headers(response)
            response["Cache-Control"] = "no-cache, no-store, must-revalidate, private"
        return response
