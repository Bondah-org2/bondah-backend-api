from django.conf import settings
from django.http import Http404, JsonResponse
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


def _json(data):
    response = JsonResponse(data, safe=False)
    response["Cache-Control"] = "public, max-age=3600"
    return response


@require_safe
def android_asset_links(request):
    """/.well-known/assetlinks.json: lets Android open bondah.org links in the app."""
    return _json(
        [
            {
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {
                    "namespace": "android_app",
                    "package_name": settings.ANDROID_APP_PACKAGE,
                    "sha256_cert_fingerprints": settings.ANDROID_APP_SHA256,
                },
            }
        ]
    )


@require_safe
def apple_app_site_association(request):
    """/.well-known/apple-app-site-association: the same for iOS, once a Team ID is set."""
    if not settings.APPLE_TEAM_ID:
        raise Http404
    app_id = f"{settings.APPLE_TEAM_ID}.{settings.IOS_BUNDLE_ID}"
    return _json(
        {
            "applinks": {
                "apps": [],
                "details": [{"appIDs": [app_id], "appID": app_id, "paths": ["/bondmaker/*"]}],
            }
        }
    )
