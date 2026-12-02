import logging
from django.conf import settings
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import Http404
from social_django.middleware import SocialAuthExceptionMiddleware
from social_core.exceptions import AuthForbidden
from django.shortcuts import render

from .error_handlers import (
    custom_bad_request,
    custom_page_not_found,
    custom_permission_denied,
    custom_server_error,
)

logger = logging.getLogger(__name__)


def _wants_html_error(request):
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return False
    accept = request.headers.get("accept", "")
    if "application/json" in accept and "text/html" not in accept:
        return False
    path = request.path or ""
    if path.startswith(("/static/", "/media/")):
        return False
    return True


class SimpleErrorPageMiddleware:
    """
    Ensures the simple custom error page is also shown during local DEBUG=True
    for HTML page requests (404 / 403 / 400 / unhandled 500), while preserving
    AJAX/JSON responses, static/media routes, and custom view error templates.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (
            settings.DEBUG
            and response.status_code == 404
            and _wants_html_error(request)
        ):
            content = getattr(response, "content", b"") or b""
            is_django_default_404 = (
                b"Using the URLconf defined in" in content
                or b"The current path," in content
                or b"<h1>Not Found</h1>" in content
            )
            if is_django_default_404:
                return custom_page_not_found(request)
        return response

    def process_exception(self, request, exception):
        if not settings.DEBUG or not _wants_html_error(request):
            return None
        if isinstance(exception, Http404):
            return custom_page_not_found(request, exception)
        if isinstance(exception, PermissionDenied):
            return custom_permission_denied(request, exception)
        if isinstance(exception, SuspiciousOperation):
            return custom_bad_request(request, exception)
        logger.exception("Unhandled error on %s", request.path)
        return custom_server_error(request)


class CustomSocialAuthExceptionMiddleware(SocialAuthExceptionMiddleware):
    def process_exception(self, request, exception):
        if isinstance(exception, AuthForbidden):
            # Catch AuthForbidden and render a premium, creative custom error page
            return render(request, "auth_forbidden.html", status=403)
        return super().process_exception(request, exception)


class UTMAttributionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        utm_params = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id']
        # Check if any UTM parameter is present in GET query params
        if any(param in request.GET for param in utm_params):
            for param in utm_params:
                val = request.GET.get(param)
                if val:
                    request.session[param] = val
        response = self.get_response(request)
        return response

