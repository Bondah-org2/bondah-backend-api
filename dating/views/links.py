from django.shortcuts import render
from django.views.decorators.http import require_safe


@require_safe
def open_bondmaker(request, username):
    """A page that opens a bondmaker's profile in the Bondah app.

    Bondah has no profiles on the web. The page is the same for every username
    and looks nothing up, so it can't be used to find out who is on Bondah.
    """
    response = render(request, "open_in_app.html", {"app_link": f"bondah://bondmaker/{username}", "username": username})
    response["X-Robots-Tag"] = "noindex"
    response["Referrer-Policy"] = "no-referrer"
    return response
