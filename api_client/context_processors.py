from django.conf import settings


def app_meta(request):
    """Expose APP_VERSION to all templates for cache busting and PWA versioning."""
    return {
        "APP_VERSION": getattr(settings, "APP_VERSION", "1.0.0"),
    }
